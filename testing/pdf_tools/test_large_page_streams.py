"""
Full-page scans produce PDF streams larger than pypdf's default 75 MB cap.

A 748-page newspaper batch OCRed for hours and then lost every document at the
merge step with "Declared stream length of 92367189 exceeds maximum allowed
length." These tests hold one page image just over that cap and send it through
every tool that reads a PDF with pypdf.
"""

from pathlib import Path
import os
import sys
import tempfile
import threading
import unittest
import zlib

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from pypdf import PdfReader, PdfWriter, get_configuration
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from modules.ocr_pdf.core import merge_page_pdfs
from modules.pdf_tools.core import (
    extract_pdf_pages,
    reduce_pdf_size,
    split_pdf_to_single_page_pdfs,
)
from utils.image_limits import MAX_OCR_PAGE_PIXELS
from utils.pdf_limits import MAX_PDF_STREAM_BYTES, scanned_page_limits

PYPDF_DEFAULT_CAP = 75_000_000

# 25.2 megapixels: well inside the toolkit's page limit, and 75.7 MB of RGB.
PAGE_WIDTH, PAGE_HEIGHT = 5100, 4950


def write_scanned_page_pdf(
    path: Path, width: int = PAGE_WIDTH, height: int = PAGE_HEIGHT
) -> int:
    """Write a one-page PDF holding one lossless RGB image. Return its length.

    This is the shape of a page PDF from Tesseract. The pixels are random so
    that zlib cannot shrink them: the stored stream stays above the cap the
    same way a noisy microfilm scan does.
    """
    samples = os.urandom(width * height * 3)
    encoded = zlib.compress(samples, 1)

    image = StreamObject()
    image._data = encoded
    image.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(width),
            NameObject("/Height"): NumberObject(height),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
            NameObject("/Filter"): NameObject("/FlateDecode"),
        }
    )

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=594)
    image_ref = writer._add_object(image)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/XObject"): DictionaryObject(
                {NameObject("/Im0"): image_ref}
            )
        }
    )
    content = DecodedStreamObject()
    content.set_data(b"q 612 0 0 594 0 0 cm /Im0 Do Q")
    page[NameObject("/Contents")] = writer._add_object(content)

    with path.open("wb") as target:
        writer.write(target)
    return len(encoded)


class LargePageStreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._temp.name)
        cls.page_pdf = cls.root / "page_0001.pdf"
        cls.stream_length = write_scanned_page_pdf(cls.page_pdf)

    @classmethod
    def tearDownClass(cls):
        cls._temp.cleanup()

    def test_the_fixture_is_over_the_pypdf_default(self):
        self.assertGreater(self.stream_length, PYPDF_DEFAULT_CAP)
        self.assertLess(PAGE_WIDTH * PAGE_HEIGHT, MAX_OCR_PAGE_PIXELS)

    def test_ocr_merge_keeps_a_page_over_the_default_cap(self):
        output = self.root / "merged_lossless.pdf"

        ok, error = merge_page_pdfs(
            [self.page_pdf], output, reduce_size_enabled=False
        )

        self.assertTrue(ok, error)
        self.assertEqual(len(PdfReader(str(output)).pages), 1)
        self.assertGreater(output.stat().st_size, PYPDF_DEFAULT_CAP)

    def test_ocr_merge_recompresses_a_page_over_the_default_cap(self):
        # The shipped default. Recompression decodes the whole image, which is
        # a second pypdf limit; a page it could not decode was left untouched
        # and silently kept at full size.
        output = self.root / "merged_balanced.pdf"

        ok, error = merge_page_pdfs(
            [self.page_pdf], output, compression_profile_key="balanced"
        )

        self.assertTrue(ok, error)
        self.assertLess(output.stat().st_size, self.stream_length)

    def test_reduce_size_reads_a_page_over_the_default_cap(self):
        output = self.root / "reduced.pdf"

        result = reduce_pdf_size(
            self.page_pdf, output, compression_profile_key="light"
        )

        self.assertTrue(result.succeeded, result.error)
        self.assertTrue(output.exists())

    def test_split_reads_a_page_over_the_default_cap(self):
        result = split_pdf_to_single_page_pdfs(self.page_pdf, self.root / "split")

        self.assertTrue(result.succeeded, result.error)
        self.assertEqual(result.details["output_count"], 1)

    def test_extract_reads_a_page_over_the_default_cap(self):
        output = self.root / "extracted.pdf"

        result = extract_pdf_pages(self.page_pdf, output, "1")

        self.assertTrue(result.succeeded, result.error)
        self.assertTrue(output.exists())


class ScannedPageLimitTests(unittest.TestCase):
    def test_the_bound_covers_one_full_page_of_rgba(self):
        self.assertGreaterEqual(MAX_PDF_STREAM_BYTES, MAX_OCR_PAGE_PIXELS * 4)

    def test_limits_are_raised_only_inside_the_block(self):
        before = get_configuration()

        with scanned_page_limits():
            inside = get_configuration()
            self.assertEqual(
                inside.maximum_declared_stream_length, MAX_PDF_STREAM_BYTES
            )
            self.assertEqual(inside.zlib_maximum_output_length, MAX_PDF_STREAM_BYTES)
            self.assertEqual(inside.image_maximum_buffer_size, MAX_PDF_STREAM_BYTES)
            # Structural limits are not about page size and stay put.
            self.assertEqual(
                inside.page_tree_maximum_entries, before.page_tree_maximum_entries
            )

        self.assertEqual(get_configuration(), before)

    def test_limits_apply_on_a_worker_thread(self):
        # Jobs run on worker threads, and pypdf's configuration does not cross
        # from the thread that set it.
        seen = {}

        def work():
            with scanned_page_limits():
                seen["limit"] = get_configuration().maximum_declared_stream_length

        worker = threading.Thread(target=work)
        worker.start()
        worker.join()

        self.assertEqual(seen["limit"], MAX_PDF_STREAM_BYTES)


if __name__ == "__main__":
    unittest.main()
