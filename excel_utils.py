import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List

import pandas as pd


@dataclass
class Product:
    name: str
    description: str
    price: str
    image_urls: List[str]
    sale_price: str = ""  # optional sale price
    url: str = ""         # optional product URL (to fill into Link)


REQUIRED_COLUMNS = {
    "Product Name": "name",
    "Description": "description",
    "Price": "price",
    "Image URL": "image_urls",
}


ALT_MAPPINGS = {
    # CSV fallback mapping: title, description, price AND sale_price, images (list)
    "name": "title",
    "description": "description",
}


def _images_list(images_field: str, limit: int = 10) -> List[str]:
    # Split on comma and collect up to `limit` non-empty trimmed URLs
    parts = [p.strip() for p in str(images_field).split(",")]
    urls: List[str] = []
    for p in parts:
        if p:
            urls.append(p)
            if len(urls) >= limit:
                break
    return urls


def _normalize_col(col: str) -> str:
    """Normalize column names: lowercase and strip non-alphanumeric characters."""
    # Remove quotes and normalize
    clean_col = str(col).strip('"').strip("'")
    return re.sub(r"[^a-z0-9]+", "", clean_col.lower())


def read_products_from_excel(excel_path: str, cap: int | None = None) -> List[Product]:
    """Read products from Excel/CSV and return as a list of Product dataclasses.

    Supports two schemas:
    1) Excel with columns: Product Name, Description, Price, Image URL
    2) CSV with columns: title, description, images, price, sale_price, optional url
    """
    file_path = Path(excel_path)
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    logging.info("[INFO] Reading data file: %s", file_path)

    if file_path.suffix.lower() in {".xls", ".xlsx"}:
        df = pd.read_excel(file_path)
    else:
        # Handle BOM and quoted headers
        df = pd.read_csv(file_path, encoding="utf-8-sig")

    # If required columns exist, use them
    if all(col in df.columns for col in REQUIRED_COLUMNS.keys()):
        working = df.copy()
        working = working.fillna("")
        if cap is not None and cap > 0:
            working = working.head(cap)
        products: List[Product] = []
        for _, row in working.iterrows():
            products.append(
                Product(
                    name=str(row["Product Name"]).strip(),
                    description=str(row["Description"]).strip(),
                    price=str(row["Price"]).strip(),
                    image_urls=_images_list(row["Image URL"], limit=10),
                    sale_price="",
                    url="",
                )
            )
        logging.info("[INFO] Loaded %d products (Excel schema)", len(products))
        return products

    # Fallback CSV schema mapping with robust column normalization
    norm_to_real = {_normalize_col(c): c for c in df.columns}
    needed = ["title", "description", "images"]
    has_price = any(k in norm_to_real for k in ("price",))
    has_sale = any(k in norm_to_real for k in ("saleprice",))
    if not all(col in norm_to_real for col in needed) or (not has_price and not has_sale):
        raise ValueError(
            "Unsupported columns. Expected either Excel schema (Product Name, Description, Price, Image URL) "
            "or CSV schema (title, description, images, price/sale_price[, url])."
        )

    title_col = norm_to_real["title"]
    desc_col = norm_to_real["description"]
    images_col = norm_to_real["images"]
    price_col = norm_to_real.get("price")
    sale_col = norm_to_real.get("saleprice")
    url_col = norm_to_real.get("url")  # handles weird headers like ""url""
    # Check for shortened URL column first (preferred)
    url_short_col = norm_to_real.get("urlshort") or norm_to_real.get("url_short")

    df = df.fillna("")
    if cap is not None and cap > 0:
        df = df.head(cap)

    products: List[Product] = []
    for _, row in df.iterrows():
        price_val = str(row[price_col]).strip() if price_col else ""
        sale_val = str(row[sale_col]).strip() if sale_col else ""
        
        # Use shortened URL if available, otherwise use original URL
        if url_short_col and url_short_col in df.columns:
            url_val = str(row[url_short_col]).strip()
            if not url_val or url_val == 'nan':
                url_val = str(row[url_col]).strip() if url_col else ""
        else:
            url_val = str(row[url_col]).strip() if url_col else ""
        
        image_urls = _images_list(row[images_col], limit=10)
        products.append(
            Product(
                name=str(row[title_col]).strip(),
                description=str(row[desc_col]).strip(),
                price=price_val,
                image_urls=image_urls,
                sale_price=sale_val,
                url=url_val,
            )
        )

    logging.info("[INFO] Loaded %d products (CSV schema)", len(products))
    return products