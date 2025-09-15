import logging
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import re
from tqdm import tqdm
from playwright.sync_api import Page, sync_playwright

from excel_utils import Product


@dataclass
class DelayConfig:
    type_min: float
    type_max: float
    between_products_min: float
    between_products_max: float
    retry_backoff_min: float
    retry_backoff_max: float


@dataclass
class BrowserConfig:
    viewport_width: int = 1280
    viewport_height: int = 800
    headless: bool = False


@dataclass
class ProductResult:
    index: int
    name: str
    status: str  # "success" | "error"
    error: Optional[str]
    image_path: Optional[str]
    screenshot_path: Optional[str]


class WhatsAppCatalogBot:
    def __init__(
        self,
        products: List[Product],
        image_paths: List[List[Optional[Path]]],
        delay_cfg: DelayConfig,
        output_base: Path,
        screenshots_dir: Path,
        logs_dir: Path,
        browser_cfg: BrowserConfig,
    ) -> None:
        self.products = products
        self.image_paths = image_paths  # list of lists (per product)
        self.delay = delay_cfg
        self.output_base = output_base
        self.screenshots_dir = screenshots_dir
        self.logs_dir = logs_dir
        self.browser_cfg = browser_cfg
        self.results: List[ProductResult] = []

    # ------------------------ Utility delays ------------------------
    def _rand(self, a: float, b: float) -> float:
        return random.uniform(a, b)

    def _type_delay(self) -> float:
        return self._rand(self.delay.type_min, self.delay.type_max)

    def _between_products(self) -> float:
        return self._rand(self.delay.between_products_min, self.delay.between_products_max)

    def _retry_backoff(self) -> float:
        return self._rand(self.delay.retry_backoff_min, self.delay.retry_backoff_max)

    # ------------------------ Core flow ------------------------
    def run(self) -> List[ProductResult]:
        logging.info("[INFO] Launching browser")
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.browser_cfg.headless)
            context = browser.new_context(
                viewport={
                    "width": self.browser_cfg.viewport_width,
                    "height": self.browser_cfg.viewport_height,
                },
            )
            page = context.new_page()
            try:
                self._login(page)
                self._open_catalog(page)
                self._process_products(page)
                self._logout(page)
            finally:
                context.close()
                browser.close()
        return self.results

    # ------------------------ Steps ------------------------
    def _login(self, page: Page) -> None:
        logging.info("[INFO] Opening WhatsApp Web")
        page.goto("https://web.whatsapp.com", wait_until="domcontentloaded")
        # Wait for QR login: user must scan. Detect any of several stable post-login selectors.
        logging.info("[INFO] Please scan the QR code. Waiting for WhatsApp to be ready...")
        ready_selectors = [
            "[role='region'] [data-testid='chat-list-search']",  # chat search
            "[data-testid='menu-bar-chat']",                    # chats button
            "[aria-label='New chat']",                          # new chat FAB
            "text=/Search or start new chat|Search/i",          # generic search
        ]
        deadline = time.time() + 300  # 5 minutes
        last_log = 0.0
        while time.time() < deadline:
            for sel in ready_selectors:
                try:
                    if page.locator(sel).first.is_visible():
                        logging.info("[SUCCESS] Login detected")
                        return
                except Exception:
                    continue
            now = time.time()
            if now - last_log > 10:
                logging.info("[INFO] Waiting for WhatsApp to become ready after QR scan...")
                last_log = now
            page.wait_for_timeout(500)
        raise TimeoutError("WhatsApp did not become ready after QR scan within 5 minutes")

    def _open_catalog(self, page: Page) -> None:
        logging.info("[INFO] Navigating to Catalog (waiting on Tools)")
        # Explicitly open Tools, then wait until the Catalog button appears.
        page.get_by_role("button", name="Tools").click(timeout=15_000)
        # Extra settle time on Tools page before Catalog becomes reliably clickable
        page.wait_for_timeout(1000)
        # Wait for Catalog to be visible (some accounts load it late)
        try:
            catalog_btn = page.get_by_role("button", name="Catalog").first
            catalog_btn.wait_for(state="visible", timeout=15_000)
            # Small buffer after visible before clicking
            page.wait_for_timeout(500)
        except Exception:
            # Retry short window
            page.get_by_role("button", name="Catalog").first.wait_for(state="visible", timeout=10_000)
        catalog_btn = page.get_by_role("button", name="Catalog").first
        catalog_btn.click()

        # Wait for the Add new item button, then click it
        try:
            add_btn = page.get_by_role("button", name="Add new item").first
            add_btn.wait_for(state="visible", timeout=15_000)
            # brief pause to ensure it's interactable
            page.wait_for_timeout(300)
            add_btn.click()
        except Exception:
            # Fallback: try alternate label
            page.get_by_role("button", name=re.compile("Add (new )?item|Add product", re.I)).first.click(timeout=10_000)
        logging.info("[SUCCESS] Catalog add form opened")

    def _process_products(self, page: Page) -> None:
        pbar = tqdm(total=len(self.products), desc="Uploading products", unit="item")
        try:
            for idx, product in enumerate(self.products, start=1):
                # For first product, form is already open from _open_catalog
                if idx > 1:
                    logging.info("[INFO] Preparing to add product %d - clicking 'Add new item'", idx)
                    try:
                        # Wait a bit for the catalog list to be fully loaded
                        page.wait_for_timeout(1000)
                        
                        # Use the exact selector from catalog_flow.py recording
                        add_btn = page.get_by_role("button", name="Add new item").first
                        add_btn.wait_for(state="visible", timeout=15_000)
                        
                        add_btn.click()
                        logging.info("[INFO] Clicked 'Add new item' for product %d", idx)
                        
                        # Wait for the add form to open
                        page.get_by_role("textbox", name="Name").first.wait_for(state="visible", timeout=10_000)
                        logging.info("[INFO] Add product form opened for product %d", idx)
                        
                    except Exception as e:
                        logging.warning("[WARN] Failed to click 'Add new item' with primary method: %s", e)
                        page.wait_for_timeout(1000)
                        
                        # Fallback: try broader pattern matching
                        try:
                            page.get_by_role("button", name=re.compile("Add (new )?item|Add product", re.I)).first.click(timeout=15_000)
                            logging.info("[INFO] Clicked 'Add new item' using fallback method for product %d", idx)
                        except Exception as fallback_error:
                            logging.error("[ERROR] All methods failed to click 'Add new item' for product %d: %s", idx, fallback_error)
                            raise

                img_paths = self.image_paths[idx - 1] if idx - 1 < len(self.image_paths) else []
                try:
                    self._add_product(page, product, img_paths, idx)
                    logging.info("[SUCCESS] Product %d uploaded: %s", idx, product.name)
                    self.results.append(
                        ProductResult(
                            index=idx,
                            name=product.name,
                            status="success",
                            error=None,
                            image_path=", ".join([str(p) for p in img_paths if p]) if img_paths else None,
                            screenshot_path=None,
                        )
                    )
                except Exception as e:
                    logging.error("[ERROR] Product %d failed: %s", idx, e)
                    ss_name = f"product_{idx}_error.png"
                    ss_path = self._save_error_screenshot(page, ss_name)
                    self.results.append(
                        ProductResult(
                            index=idx,
                            name=product.name,
                            status="error",
                            error=str(e),
                            image_path=", ".join([str(p) for p in img_paths if p]) if img_paths else None,
                            screenshot_path=str(ss_path) if ss_path else None,
                        )
                    )
                finally:
                    pbar.update(1)
                    page.wait_for_timeout(int(self._between_products() * 1000))
        finally:
            pbar.close()

    def _add_product(self, page: Page, product: Product, img_paths: List[Optional[Path]], idx: int) -> None:
        # Retry once on failure
        try:
            self._add_product_once(page, product, img_paths, idx)
        except Exception as e:
            logging.warning("[INFO] Retry for product %d after error: %s", idx, e)
            page.wait_for_timeout(int(self._retry_backoff() * 1000))
            self._add_product_once(page, product, img_paths, idx)

    def _add_product_once(self, page: Page, product: Product, img_paths: List[Optional[Path]], idx: int) -> None:
        # We are already on the add form (opened in _open_catalog). Ensure the form is ready.
        page.get_by_role("textbox", name="Name").first.wait_for(state="visible", timeout=60_000)

        # Use recorded role-based selectors for inputs (from output/catalog_flow.py)
        # Name
        name_box = page.get_by_role("textbox", name="Name").first
        name_box.click()
        try:
            name_box.fill("")
        except Exception:
            pass
        page.wait_for_timeout(int(self._type_delay() * 1000))
        try:
            name_box.fill(product.name)
        except Exception:
            page.keyboard.type(product.name, delay=int(self._type_delay() * 1000))

        # Price mapping: Price comes from product.price, Sale Price comes from product.sale_price
        sale_value = str(getattr(product, "sale_price", "")).strip()
        price_value = str(product.price).strip()

        # Fill primary Price field from price
        price_box = page.get_by_role("textbox", name="Price", exact=True).first
        price_box.click()
        try:
            price_box.fill("")
        except Exception:
            pass
        page.wait_for_timeout(int(self._type_delay() * 1000))
        try:
            price_box.fill(price_value)
        except Exception:
            page.keyboard.type(price_value, delay=int(self._type_delay() * 1000))

        # If sale_price provided, fill the Sale Price field too
        if sale_value:
            page.wait_for_timeout(200)
            try:
                sale_box = page.get_by_role("textbox", name=re.compile("Sale price|Sale Price|Discounted price|Offer price", re.I)).first
                if sale_box.is_visible():
                    sale_box.click()
                    try:
                        sale_box.fill("")
                    except Exception:
                        pass
                    page.wait_for_timeout(int(self._type_delay() * 1000))
                    try:
                        sale_box.fill(sale_value)
                    except Exception:
                        page.keyboard.type(sale_value, delay=int(self._type_delay() * 1000))
            except Exception:
                logging.warning("[WARN] Sale Price field not found; continuing without it")

        # Description
        desc_box = page.get_by_role("textbox", name="Description").first
        desc_box.click()
        try:
            desc_box.fill("")
        except Exception:
            pass
        page.wait_for_timeout(int(self._type_delay() * 1000))
        try:
            desc_box.fill(product.description)
        except Exception:
            page.keyboard.type(product.description, delay=int(self._type_delay() * 1000))

        # Proactively expand advanced/more fields so Link/Country are visible
        for btn_text in ("More fields", "More details", "More", "Add link", "Add more details"):
            try:
                btn = page.get_by_role("button", name=re.compile(btn_text, re.I)).first
                if btn.is_visible():
                    btn.click(timeout=1500)
                    page.wait_for_timeout(200)
            except Exception:
                continue
        # Allow UI to render expanded fields before locating Link/Country
        page.wait_for_timeout(800)

        # Optional: Link (URL) if present in CSV
        url_val = str(getattr(product, 'url', "")).strip()
        if url_val and url_val != 'nan':
            # Ensure URL has a scheme; WhatsApp may reject bare domains
            if not re.match(r"^https?://", url_val, re.I):
                url_val = f"https://{url_val}"

            filled = False
            logging.info("[INFO] Entering pre-shortened URL: %s (length: %d)", url_val, len(url_val))
            
            # Simple URL entry function for pre-shortened URLs
            def enter_shortened_url(target_element, url_value, method_name):
                """Enters pre-shortened URL directly"""
                logging.info("[INFO] %s - Entering URL: %s (length: %d)", method_name, url_value, len(url_value))
                
                try:
                    # Focus field
                    target_element.click()
                    page.wait_for_timeout(500)
                    
                    # Clear field
                    page.keyboard.press("Control+A")
                    page.keyboard.press("Delete")
                    page.wait_for_timeout(300)
                    
                    # Type URL at moderate speed
                    page.keyboard.type(url_value, delay=80)
                    page.wait_for_timeout(1000)
                    
                    # Verify final content
                    final_content = target_element.inner_text().strip()
                    success = len(final_content) >= len(url_value) * 0.9
                    
                    logging.info("[INFO] %s - Result: '%s' (success: %s)", method_name, final_content, success)
                    return success
                    
                except Exception as e:
                    logging.error("[ERROR] %s - Failed: %s", method_name, e)
                    return False
            
            def commit_field_value():
                """Clicks outside the field to commit the value"""
                page.wait_for_timeout(500)
                try:
                    page.get_by_role("textbox", name="Description").first.click()
                    logging.info("[INFO] Committed by clicking Description field")
                except Exception:
                    try:
                        page.get_by_role("textbox", name="Price").first.click()
                        logging.info("[INFO] Committed by clicking Price field")
                    except Exception:
                        page.click("body")
                        logging.info("[INFO] Committed by clicking body")
                page.wait_for_timeout(300)
            
            # Method 1: Target Link field specifically using role and then find the paragraph
            try:
                # First find the Link textbox container, then target its paragraph
                link_container = page.get_by_role("textbox", name=re.compile(r"Link.*optional", re.I)).first
                if link_container.is_visible():
                    logging.info("[INFO] Found Link textbox container")
                    # Find the paragraph inside this specific container
                    link_field = link_container.locator("p.selectable-text.copyable-text").first
                    if link_field.is_visible():
                        logging.info("[INFO] Found Link field paragraph inside container")
                        
                        # Use the URL entry function
                        if enter_shortened_url(link_field, url_val, "Method 1 (Role-based)"):
                            filled = True
                            commit_field_value()
                            logging.info("[SUCCESS] Method 1 - URL successfully entered")
            except Exception as e:
                logging.warning("[WARN] Method 1 failed: %s", e)

            # Method 2: Use more specific XPath that targets Link field area
            if not filled:
                try:
                    # Look for the Link field by finding text "Link (optional)" first, then target nearby input
                    link_label_area = page.locator("text=Link (optional)").first
                    if link_label_area.is_visible():
                        logging.info("[INFO] Found 'Link (optional)' label")
                        # Find the input field near this label
                        link_field = link_label_area.locator("../following-sibling::*//p.selectable-text").first
                        if not link_field.is_visible():
                            # Try finding it in parent container
                            link_field = link_label_area.locator("../..//p.selectable-text").first
                        
                        if link_field.is_visible():
                            logging.info("[INFO] Found Link field near label")
                            
                            # Use the URL entry function
                            if enter_shortened_url(link_field, url_val, "Method 2 (Label-based)"):
                                filled = True
                                commit_field_value()
                                logging.info("[SUCCESS] Method 2 - URL successfully entered")
                except Exception as e:
                    logging.warning("[WARN] Method 2 failed: %s", e)

            # Method 3: Role-based selector with simplified approach
            if not filled:
                try:
                    link_container = page.get_by_role("textbox", name=re.compile(r"Link|Website|Product link", re.I)).first
                    if link_container.is_visible():
                        logging.info("[INFO] Found Link field using role selector")
                        # Try to find the paragraph inside
                        inner_p = link_container.locator("p").first
                        if inner_p.is_visible():
                            # Use the URL entry function
                            if enter_shortened_url(inner_p, url_val, "Method 3 (Role + paragraph)"):
                                filled = True
                                commit_field_value()
                                logging.info("[SUCCESS] Method 3 - URL successfully entered")
                except Exception as e:
                    logging.warning("[WARN] Method 3 failed: %s", e)

            if not filled:
                logging.warning("[WARN] All methods failed to fill Link field")
            else:
                logging.info("[SUCCESS] Link field filled successfully")

        # Optional: Country radio 'India' (add short delay for UI to render this section)
        page.wait_for_timeout(500)
        country_set = False
        try:
            # First try the recorded approach - direct radio button
            india_radio = page.get_by_role("radio", name=re.compile("India|Country of origin: India", re.I)).first
            india_radio.wait_for(state="visible", timeout=3000)
            india_radio.check()
            country_set = True
            logging.info("[INFO] Country selected via direct radio: India")
        except Exception:
            logging.info("[INFO] Direct radio not found, trying country field approach")
            # Try country field approach (click field to open modal, then select)
            try:
                # Look for country field using the provided selectors
                country_selectors = [
                    "#app > div._aiwn._aiwm.app-wrapper-web.font-fix.os-win.xdzy7l0.xoeyzqq > div.x78zum5.xdt5ytf.x5yr21d > div > div.x10l6tqk.x13vifvy.x1o0tod.x78zum5.xh8yej3.x5yr21d.x6ikm8r.x10wlt62.x47corl > div.x9f619.x1n2onr6.x5yr21d.x6ikm8r.x10wlt62.x17dzmu4.x1i1dayz.x2ipvbc.x1w8yi2h.xyyilfv.x1iyjqo2.x12xzxwr > span > div > span > div > div.x1n2onr6.xupqr0c.x78zum5.x1r8uery.x1iyjqo2.xdt5ytf.x6ikm8r.x1odjw0f.x1hc1fzr.x1tkvqr7 > div > div:nth-child(8) > div > div._alc_._ald3 > div._aldd.false > div > div > p",
                    "xpath=/html/body/div[1]/div/div[1]/div[3]/div/div[2]/div[2]/span/div/span/div/div[2]/div/div[8]/div/div[2]/div[1]/div/div/p"
                ]
                
                country_field = None
                for selector in country_selectors:
                    try:
                        if selector.startswith("xpath="):
                            country_field = page.locator(selector).first
                        else:
                            country_field = page.locator(selector).first
                        if country_field.is_visible():
                            break
                    except Exception:
                        continue
                
                if country_field and country_field.is_visible():
                    logging.info("[INFO] Found country field, clicking to open selection")
                    country_field.click()
                    page.wait_for_timeout(1000)  # Wait for modal to open
                    
                    # Now look for India radio button in the modal
                    india_radio_selectors = [
                        "input#IN[type='radio'][value='IN']",
                        "xpath=/html/body/div[1]/div/div[1]/span[2]/div/div/div/div/div/div/div/div[1]/div/div[3]/form/ol/li[1]/div/div[1]/input",
                        "input[value='IN']",
                        "[role='radio'][name*='India']"
                    ]
                    
                    india_selected = False
                    for radio_selector in india_radio_selectors:
                        try:
                            if radio_selector.startswith("xpath="):
                                india_radio = page.locator(radio_selector).first
                            else:
                                india_radio = page.locator(radio_selector).first
                            
                            if india_radio.is_visible():
                                logging.info("[INFO] Found India radio button, selecting")
                                india_radio.click()
                                page.wait_for_timeout(500)
                                
                                # Click Save button in the modal
                                try:
                                    save_btn = page.get_by_role("button", name="Save").first
                                    if save_btn.is_visible():
                                        save_btn.click()
                                        page.wait_for_timeout(1000)
                                        logging.info("[INFO] Clicked Save in country modal")
                                except Exception:
                                    # Try other ways to close the modal
                                    page.keyboard.press("Escape")
                                    page.wait_for_timeout(500)
                                
                                india_selected = True
                                country_set = True
                                logging.info("[INFO] Country selected via modal: India")
                                break
                        except Exception as e:
                            logging.debug("[DEBUG] Radio selector failed: %s - %s", radio_selector, e)
                            continue
                    
                    if not india_selected:
                        logging.warning("[WARN] Could not find India radio button in modal")
                else:
                    logging.warning("[WARN] Could not find country field")
                    
            except Exception as e:
                logging.warning("[WARN] Country field approach failed: %s", e)
            
            # Fallback: try dropdown/select patterns
            if not country_set:
                try:
                    dd = page.locator("[role='combobox'][aria-label*='Country' i], [aria-label*='Country of origin' i]").first
                    if dd.is_visible():
                        dd.click()
                        page.wait_for_timeout(400)
                        page.keyboard.type("India", delay=60)
                        page.keyboard.press("Enter")
                        country_set = True
                        logging.info("[INFO] Country selected via combobox: India")
                except Exception:
                    pass
            
            # Final fallback: click label then type into any country input
            if not country_set:
                try:
                    lbl = page.locator("label:has-text('Country')").first
                    if lbl.is_visible():
                        lbl.click()
                        page.wait_for_timeout(300)
                        page.keyboard.type("India", delay=60)
                        page.keyboard.press("Enter")
                        country_set = True
                        logging.info("[INFO] Country selected via label typing fallback: India")
                except Exception:
                    pass
                    
        if not country_set:
            logging.warning("[WARN] Country of origin not set; proceeding")
        # Small pause before images
        page.wait_for_timeout(500)

        # Upload up to 10 images
        valid_imgs = [p for p in img_paths if p and Path(p).exists()][:10]
        if not valid_imgs:
            raise RuntimeError(f"No valid images for product {idx}")
        # Upload all images in one shot if possible (Playwright supports multiple files)
        try:
            add_btn = page.get_by_role("button", name=re.compile("Add additional image|Add image", re.I)).first
            add_btn.set_input_files([str(p) for p in valid_imgs])
        except Exception:
            # Fallback: upload one-by-one
            for i, img in enumerate(valid_imgs, start=1):
                try:
                    page.get_by_role("button", name=re.compile("Add additional image|Add image", re.I)).first.set_input_files(str(img))
                except Exception:
                    with page.expect_file_chooser() as fc:
                        page.get_by_role("button", name=re.compile("Add additional image|Add image", re.I)).first.click()
                    fc.value.set_files(str(img))
                page.wait_for_timeout(int(self._type_delay() * 1000))

        # Save/Submit product - handle the proper Save -> "Add to catalog" flow
        logging.info("[INFO] Saving product to catalog")
        try:
            # First try to find and click Save button with multiple strategies
            save_clicked = False
            
            # Strategy 1: Direct role-based Save button
            try:
                save_btn = page.get_by_role("button", name=re.compile("Save", re.I)).first
                save_btn.wait_for(state="visible", timeout=5000)
                save_btn.click()
                save_clicked = True
                logging.info("[INFO] Clicked Save button using role selector")
            except Exception as e:
                logging.debug("[DEBUG] Role-based Save failed: %s", e)
            
            # Strategy 2: Try CSS selectors for Save button
            if not save_clicked:
                save_selectors = [
                    "button:has-text('Save')",
                    "[role='button']:has-text('Save')",
                    "button[type='submit']",
                    "[aria-label*='Save']"
                ]
                
                for selector in save_selectors:
                    try:
                        save_element = page.locator(selector).first
                        if save_element.is_visible():
                            save_element.click()
                            save_clicked = True
                            logging.info("[INFO] Clicked Save button using selector: %s", selector)
                            break
                    except Exception:
                        continue
            
            # If Save button clicked or we proceed anyway, wait a moment
            if save_clicked:
                page.wait_for_timeout(1000)
            else:
                logging.warning("[WARN] Could not find Save button, proceeding to 'Add to catalog'")
                page.wait_for_timeout(500)
            
            # Then click "Add to catalog" button using the exact selector provided
            add_to_catalog_selectors = [
                "#app > div._aiwn._aiwm.app-wrapper-web.font-fix.os-win.xdzy7l0.xoeyzqq > div.x78zum5.xdt5ytf.x5yr21d > div > div.x10l6tqk.x13vifvy.x1o0tod.x78zum5.xh8yej3.x5yr21d.x6ikm8r.x10wlt62.x47corl > div.x9f619.x1n2onr6.x5yr21d.x6ikm8r.x10wlt62.x17dzmu4.x1i1dayz.x2ipvbc.x1w8yi2h.xyyilfv.x1iyjqo2.x12xzxwr > span > div > span > div > header > div > div.x1iyjqo2.x6ikm8r.x10wlt62.x1mzt3pk.x6prxxf.x1o2sk6j > h1 > div > div > div > div > div.html-div.xdj266r.x14z9mp.xat24cr.x1lziwak.xexx8yu.x18d9i69.x78zum5.xl56j7k.x1ejq31n.x18oe1m7.x1sy0etr.xstzfhl.x1so62im.x1syfmzz.x1ja2u2z.x1yxkqql.x9f619.xd4jo15.xb38kn4.xyia3qj.xn58pb5.x1vqgdyp.x4m7ku4.x18k3gql.x1vlhy1p.x4wrhlh.x18cpw0e > div > span",
                "xpath=/html/body/div[1]/div/div[1]/div[3]/div/div[2]/div[2]/span/div/span/div/header/div/div[2]/h1/div/div/div/div/div[1]",
                "#app > div._aiwn._aiwm.app-wrapper-web.font-fix.os-win.xdzy7l0.xoeyzqq > div.x78zum5.xdt5ytf.x5yr21d > div > div.x10l6tqk.x13vifvy.x1o0tod.x78zum5.xh8yej3.x5yr21d.x6ikm8r.x10wlt62.x47corl > div.x9f619.x1n2onr6.x5yr21d.x6ikm8r.x10wlt62.x17dzmu4.x1i1dayz.x2ipvbc.x1w8yi2h.xyyilfv.x1iyjqo2.x12xzxwr > span > div > span > div > header > div > div.x1iyjqo2.x6ikm8r.x10wlt62.x1mzt3pk.x6prxxf.x1o2sk6j > h1 > div > div > div > div > div.html-div.xdj266r.x14z9mp.xat24cr.x1lziwak.xexx8yu.x18d9i69.x78zum5.xl56j7k.x1ejq31n.x18oe1m7.x1sy0etr.xstzfhl.x1so62im.x1syfmzz.x1ja2u2z.x1yxkqql.x9f619.xd4jo15.xb38kn4.xyia3qj.xn58pb5.x1vqgdyp.x4m7ku4.x18k3gql.x1vlhy1p.x4wrhlh.x18cpw0e"
            ]
            
            add_to_catalog_clicked = False
            for selector in add_to_catalog_selectors:
                try:
                    if selector.startswith("xpath="):
                        add_btn = page.locator(selector).first
                    else:
                        add_btn = page.locator(selector).first
                    
                    # Wait for the button to be visible and clickable
                    add_btn.wait_for(state="visible", timeout=5000)  # Reduced timeout
                    page.wait_for_timeout(300)  # Small buffer
                    
                    add_btn.click()
                    add_to_catalog_clicked = True
                    logging.info("[INFO] Clicked 'Add to catalog' button using selector: %s", selector[:50] + "...")
                    break
                    
                except Exception as e:
                    logging.debug("[DEBUG] Selector failed: %s - %s", selector[:50], e)
                    continue
            
            if not add_to_catalog_clicked:
                # Try role-based approach as fallback
                try:
                    add_to_catalog_btn = page.get_by_role("button", name=re.compile("Add to catalog", re.I)).first
                    add_to_catalog_btn.wait_for(state="visible", timeout=3000)  # Reduced timeout
                    add_to_catalog_btn.click()
                    add_to_catalog_clicked = True
                    logging.info("[INFO] Clicked 'Add to catalog' using role selector")
                except Exception as e:
                    logging.warning("[WARN] Role-based 'Add to catalog' failed: %s", e)
            
            if add_to_catalog_clicked:
                # Wait for product to be saved and return to catalog list
                logging.info("[INFO] Waiting for product to be saved...")
                
                # Wait for success indicators or return to catalog list
                success_indicators = [
                    "text=/Added to your catalog|Product added|Successfully added/i",
                    "[data-testid='success']",
                    "text=/Success/i"
                ]
                
                saved_successfully = False
                for indicator in success_indicators:
                    try:
                        page.wait_for_selector(indicator, timeout=3000)  # Reduced timeout
                        saved_successfully = True
                        logging.info("[INFO] Product save success detected")
                        break
                    except Exception:
                        continue
                
                # Wait for return to catalog list ("Add new item" button visible)
                try:
                    page.wait_for_selector("button:has-text('Add new item'), [role='button']:has-text('Add new item')", timeout=8000)  # Reduced timeout
                    logging.info("[INFO] Returned to catalog list - ready for next product")
                except Exception:
                    logging.warning("[WARN] Did not detect return to catalog list, proceeding anyway")
                
                # Additional wait to ensure everything is settled
                page.wait_for_timeout(1000)  # Reduced wait
                
            else:
                raise Exception("Could not click 'Add to catalog' button with any method")
            
        except Exception as e:
            logging.error("[ERROR] Save flow failed: %s", e)
            # Emergency fallback: try any button with catalog text
            try:
                page.click("button:has-text('catalog'), [role='button']:has-text('catalog')", timeout=2000)  # Reduced timeout
                logging.info("[INFO] Emergency fallback: clicked any catalog button")
                page.wait_for_timeout(2000)  # Reduced wait
            except Exception:
                logging.error("[ERROR] All save methods failed - product may not be saved")
        
        # Wait to return to Catalog list (so next product can click Add new item)
        try:
            logging.info("[INFO] Waiting for return to catalog list...")
            
            # Look for "Add new item" button to confirm we're back in catalog list
            add_new_selectors = [
                "button:has-text('Add new item')",
                "[role='button']:has-text('Add new item')",
                "button:has-text('Add item')",
                "[aria-label*='Add'][aria-label*='item']"
            ]
            
            back_to_list = False
            wait_time = 8000  # Reduced to 8 seconds max wait
            
            for selector in add_new_selectors:
                try:
                    page.wait_for_selector(selector, state="visible", timeout=wait_time)
                    back_to_list = True
                    logging.info("[INFO] Confirmed return to catalog list - 'Add new item' button is visible")
                    break
                except Exception:
                    continue
            
            if not back_to_list:
                logging.warning("[WARN] Could not confirm return to catalog list within %ds, proceeding anyway", wait_time/1000)
                # Quick fallback: just wait a short time and continue
                page.wait_for_timeout(2000)  # Brief wait
                logging.info("[INFO] Proceeding with next product after brief wait")
            else:
                # Final wait to ensure everything is settled before next product
                page.wait_for_timeout(1000)  # Reduced wait when successful
                logging.info("[INFO] Ready for next product")
                    
        except Exception as e:
            logging.warning("[WARN] Error during catalog return wait: %s", e)
            # Give some time anyway but much shorter
            page.wait_for_timeout(2000)

    def _logout(self, page: Page) -> None:
        logging.info("[INFO] Logging out")
        page.click("button[aria-label='Menu']", timeout=30_000)
        page.click("text=Log out", timeout=30_000)
        page.wait_for_selector("text=Use WhatsApp on your computer", timeout=60_000)
        logging.info("[SUCCESS] Logged out")

    def _save_error_screenshot(self, page: Page, filename: str) -> Optional[Path]:
        path = self.screenshots_dir / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            page.screenshot(path=str(path), full_page=True)
            logging.info("[INFO] Saved screenshot: %s", path)
            return path
        except Exception as e:
            logging.error("[ERROR] Failed to save screenshot %s: %s", path, e)
            return None