"""Pre-decode bounds for image tools that allocate full-page buffers."""

from pathlib import Path
from io import BytesIO

from PIL import Image

# A 600 DPI letter scan is about 34 million pixels. Allow one such page,
# while bounding the multiple full-frame arrays used by OpenCV and OCR.
MAX_PAGE_PIXELS = 40_000_000
MAX_DOCUMENT_PIXELS = 80_000_000
MAX_DOCUMENT_PAGES = 300
MAX_ENCODED_BYTES = 128 * 1024 * 1024

# OCR to PDF holds one page at a time, so its page bound is the largest image
# Pillow will open at all: twice Image.MAX_IMAGE_PIXELS, past which Pillow
# raises DecompressionBombError. The 40-million figure above shut out the
# material the tool exists for -- a newspaper spread scanned at 400 DPI is
# 50 to 130 million pixels.
MAX_OCR_PAGE_PIXELS = 178_956_970


def check_image_page(
    image: Image.Image, source: str | Path, max_pixels: int | None = None
) -> int:
    limit = MAX_PAGE_PIXELS if max_pixels is None else max_pixels
    width, height = image.size
    pixels = width * height
    if width <= 0 or height <= 0 or pixels > limit:
        raise ValueError(
            f"Image page exceeds the {limit:,}-pixel processing limit: {source}"
        )
    return pixels


def read_checked_image_file(path: str | Path) -> tuple[bytes, object]:
    """Validate and return one stable, size-bounded encoded image snapshot."""
    with Path(path).open("rb") as source:
        encoded = source.read(MAX_ENCODED_BYTES + 1)
    if len(encoded) > MAX_ENCODED_BYTES:
        raise ValueError(
            f"Image file exceeds the {MAX_ENCODED_BYTES:,}-byte processing limit: {path}"
        )
    with Image.open(BytesIO(encoded)) as image:
        check_image_page(image, path)
        dpi = image.info.get("dpi")
    return encoded, dpi
