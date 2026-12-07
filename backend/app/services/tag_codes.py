"""Read the QR code and barcode on a clothing tag.

Many tags carry a QR code that opens the product's page on the brand's site, and a barcode
(EAN or UPC) for the exact product. Both are found in the full-size upload, before it is
scaled down, since a tag's QR code is often only a few millimetres wide.
"""

import logging
import re
from io import BytesIO
from pathlib import Path

import zxingcpp
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from app.config import get_settings
from app.services.image_service import ImageTooLargeError
from app.services.photo_search import valid_web_url

logger = logging.getLogger(__name__)

PRODUCT_BARCODES = {"EAN13", "EAN8", "UPCA", "UPCE"}
# Some tags print the address without its scheme, e.g. "www.brand.example/qr/0123".
BARE_ADDRESS = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+/\S+$", re.I)


def read_tag_codes(content: bytes) -> tuple[str | None, str | None]:
    """(product page from a QR code, barcode digits) found on the tag, each None if absent."""
    register_heif_opener()  # iPhone photos arrive as HEIC
    with Image.open(BytesIO(content)) as image:
        pixels = image.size[0] * image.size[1]
        limit = int(get_settings().max_image_megapixels * 1_000_000)
        if pixels > limit:
            raise ImageTooLargeError(pixels, limit)
        gray = ImageOps.exif_transpose(image).convert("L")
    url = barcode = None
    for found in zxingcpp.read_barcodes(gray):
        text = found.text.strip()
        if url is None and found.format.name == "QRCode":
            url = valid_web_url(f"https://{text}" if BARE_ADDRESS.match(text) else text)
        elif barcode is None and found.format.name in PRODUCT_BARCODES and text.isdigit():
            barcode = text
    return url, barcode


def tag_codes_or_none(content: bytes) -> tuple[str | None, str | None]:
    """read_tag_codes, but a tag whose codes cannot be read is simply a tag without codes."""
    try:
        return read_tag_codes(content)
    except Exception as e:
        logger.info(f"Tag codes not read: {type(e).__name__}: {e}")
        return None, None


def tag_page_on_files(*paths: Path | None) -> str | None:
    """The product page from the first QR code found in these stored photos, if any."""
    for path in paths:
        if path is None:
            continue
        try:
            content = path.read_bytes()
        except OSError:
            continue
        url, _ = tag_codes_or_none(content)
        if url:
            return url
    return None
