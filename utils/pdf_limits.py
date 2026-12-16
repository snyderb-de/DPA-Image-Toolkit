"""pypdf resource limits sized for full-page archival scans.

pypdf refuses any stream longer than 75 MB, and any image that decodes to more
than 75 MB, as a defence against hostile PDFs. A scanned page is one image, and
Tesseract embeds it losslessly: a 30-megapixel newspaper page is 90 MB of RGB
before compression and often more than 75 MB after it. With the defaults in
place every such page failed at the merge step, after the whole document had
already been OCRed.

The bound here is the toolkit's own. An OCR page may hold MAX_OCR_PAGE_PIXELS
pixels, so one page image can never be larger than that many RGBA samples plus
container overhead. Anything above it is still refused.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from utils.image_limits import MAX_OCR_PAGE_PIXELS

_BYTES_PER_PIXEL = 4  # 8-bit RGBA, the widest page pypdf hands back
_CONTAINER_OVERHEAD = 16 * 1024 * 1024  # filter bytes, predictors, zlib framing

MAX_PDF_STREAM_BYTES = MAX_OCR_PAGE_PIXELS * _BYTES_PER_PIXEL + _CONTAINER_OVERHEAD

# Every pypdf limit that measures one stream or one decoded image. The limits
# on counts, depths and row widths keep their defaults.
_PAGE_SIZED_LIMITS = (
    "maximum_declared_stream_length",
    "array_based_stream_maximum_output_length",
    "zlib_maximum_output_length",
    "lzw_maximum_output_length",
    "run_length_maximum_output_length",
    "jbig2_maximum_output_length",
    "image_maximum_buffer_size",
)


@contextmanager
def scanned_page_limits() -> Iterator[None]:
    """Let pypdf read and rewrite page images up to the toolkit's page limit.

    pypdf keeps its configuration per thread, and jobs run on worker threads,
    so this has to wrap the pypdf work itself rather than be set once at
    start-up.
    """
    from pypdf import apply_configuration

    with apply_configuration(
        **{name: MAX_PDF_STREAM_BYTES for name in _PAGE_SIZED_LIMITS}
    ):
        yield
