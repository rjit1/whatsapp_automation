import io
import logging
import os
from pathlib import Path
from typing import Iterable, List, Optional

import requests
from PIL import Image

MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5MB
ALLOWED_FORMATS = {"JPEG", "PNG"}


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _save_image(image: Image.Image, target_path: Path, fmt: str) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "JPEG":
        image = image.convert("RGB")  # ensure no alpha
        image.save(target_path, format="JPEG", quality=90, optimize=True)
    elif fmt == "PNG":
        image.save(target_path, format="PNG", optimize=True)
    else:
        raise ValueError(f"Unsupported output format: {fmt}")


def _enforce_size_limit(path: Path) -> None:
    if path.stat().st_size > MAX_IMAGE_SIZE_BYTES:
        raise ValueError(f"Image exceeds 5MB after processing: {path}")


def download_images(image_urls: Iterable[str], dest_dir: str | Path) -> List[Optional[Path]]:
    """Download images to dest_dir with predictable names (1.jpg, 2.jpg, ...).

    - Converts WebP and unknown formats to JPEG
    - Keeps PNG/JPEG as-is but re-saves to ensure validity
    - Validates max 5MB size

    Returns list of Paths (or None for failures) in input order.
    """
    dest = ensure_dir(dest_dir)

    results: List[Optional[Path]] = []
    for idx, url in enumerate(image_urls, start=1):
        try:
            if not url:
                raise ValueError("Empty image URL")

            logging.info("[INFO] Downloading image %d from %s", idx, url)
            resp = requests.get(url, timeout=45)
            resp.raise_for_status()

            content = resp.content
            if len(content) > MAX_IMAGE_SIZE_BYTES:
                raise ValueError(f"Image {idx} exceeds 5MB limit (downloaded size)")

            # Open via Pillow from bytes to detect/convert
            with Image.open(io.BytesIO(content)) as img:
                fmt = (img.format or "").upper()
                if fmt in ALLOWED_FORMATS:
                    # Preserve format but normalize filename extension
                    ext = ".jpg" if fmt == "JPEG" else ".png"
                    out_path = dest / f"{idx}{ext}"
                    _save_image(img, out_path, fmt)
                else:
                    # Convert to JPEG
                    out_path = dest / f"{idx}.jpg"
                    _save_image(img, out_path, "JPEG")

            _enforce_size_limit(out_path)
            results.append(out_path)
            logging.info("[SUCCESS] Saved image %d -> %s", idx, out_path)
        except Exception as e:
            logging.error("[ERROR] Failed to download/validate image %d: %s", idx, e)
            results.append(None)

    return results