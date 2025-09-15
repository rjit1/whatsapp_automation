import csv
import json
import logging
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import yaml
from tqdm import tqdm

from excel_utils import read_products_from_excel
from image_utils import download_images, ensure_dir
from whatsapp_bot import BrowserConfig, DelayConfig, WhatsAppCatalogBot


def setup_logging(logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


def load_config(path: str | Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        if str(path).endswith(".json"):
            return json.load(f)
        return yaml.safe_load(f)


def run(config_path: str) -> None:
    config = load_config(config_path)

    # Extract config
    excel_path = config.get("excel_path", "e:/catalog_automation/products.xlsx")
    product_cap = int(config.get("product_cap", 50))

    delays = config.get("delays", {})
    delay_cfg = DelayConfig(
        type_min=float(delays.get("type_min", 0.3)),
        type_max=float(delays.get("type_max", 0.8)),
        between_products_min=float(delays.get("between_products_min", 1.0)),
        between_products_max=float(delays.get("between_products_max", 3.0)),
        retry_backoff_min=float(delays.get("retry_backoff_min", 2.0)),
        retry_backoff_max=float(delays.get("retry_backoff_max", 4.0)),
    )

    output_cfg = config.get("output", {})
    base_dir = Path(output_cfg.get("base_dir", "e:/catalog_automation/output"))
    screenshots_dir = Path(output_cfg.get("screenshots_dir", str(base_dir / "screenshots")))
    logs_dir = Path(output_cfg.get("logs_dir", str(base_dir / "logs")))
    reports_dir = Path(output_cfg.get("reports_dir", str(base_dir / "reports")))

    browser_cfg_dict = config.get("browser", {})
    browser_cfg = BrowserConfig(
        viewport_width=int(browser_cfg_dict.get("viewport_width", 1280)),
        viewport_height=int(browser_cfg_dict.get("viewport_height", 800)),
        headless=bool(browser_cfg_dict.get("headless", False)),
    )

    # Setup logging
    setup_logging(logs_dir)
    logging.info("[INFO] Starting WhatsApp Catalog Uploader")

    # Read products
    products = read_products_from_excel(excel_path, cap=product_cap)

    # Download images
    temp_images = ensure_dir(base_dir / "temp_images")
    # Flatten: download all images across all products in a single list, but we will
    # map them back per product as lists of paths.
    all_urls: list[str] = []
    per_product_counts: list[int] = []
    for p in products:
        urls = p.image_urls[:10]
        per_product_counts.append(len(urls))
        all_urls.extend(urls)

    all_paths = download_images(all_urls, temp_images)

    # Re-slice into per-product lists of Paths
    image_paths_per_product: list[list[Path | None]] = []
    cursor = 0
    for count in per_product_counts:
        chunk = all_paths[cursor:cursor+count]
        image_paths_per_product.append(chunk)
        cursor += count

    bot = WhatsAppCatalogBot(
        products=products,
        image_paths=image_paths_per_product,
        delay_cfg=delay_cfg,
        output_base=base_dir,
        screenshots_dir=screenshots_dir,
        logs_dir=logs_dir,
        browser_cfg=browser_cfg,
    )

    # Run bot
    results = bot.run()

    # Create reports
    reports_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')

    # Summary JSON
    summary_path = reports_dir / f"summary_{timestamp}.json"
    summary = {
        "excel_path": excel_path,
        "product_count": len(products),
        "image_count": sum(len([p for p in paths if p]) for paths in image_paths_per_product),
        "timestamp": datetime.now().isoformat(),
        "delays": asdict(delay_cfg),
        "browser": {
            "viewport_width": browser_cfg.viewport_width,
            "viewport_height": browser_cfg.viewport_height,
            "headless": browser_cfg.headless,
        },
        "success_count": sum(1 for r in results if r.status == "success"),
        "error_count": sum(1 for r in results if r.status == "error"),
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Detailed JSON per row
    details_path = reports_dir / f"details_{timestamp}.json"
    details_payload = [
        {
            "index": r.index,
            "name": r.name,
            "status": r.status,
            "error": r.error,
            "image_path": r.image_path,
            "screenshot_path": r.screenshot_path,
        }
        for r in results
    ]
    details_path.write_text(json.dumps(details_payload, indent=2), encoding="utf-8")

    # Detailed CSV per row
    csv_path = reports_dir / f"details_{timestamp}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["index", "name", "status", "error", "image_path", "screenshot_path"]) 
        for r in results:
            writer.writerow([r.index, r.name, r.status, r.error or "", r.image_path or "", r.screenshot_path or ""]) 

    logging.info("[SUCCESS] Run complete. Summary: %s | Details: %s | CSV: %s", summary_path, details_path, csv_path)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python main.py <config.yaml|json>")
        sys.exit(1)
    run(sys.argv[1])