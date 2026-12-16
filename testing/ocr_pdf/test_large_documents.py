"""
OCR to PDF on real archival volumes: big pages, and many of them.

A batch of 18th-century newspaper volumes -- 400 DPI spreads of 50 to 130
million pixels, 28 to 155 pages a volume, stored as multi-page greyscale TIFFs
-- could not be OCRed at all. These tests pin the four things that stopped it.
"""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from pypdf import PdfReader

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from modules.ocr_pdf import core as ocr_core
from modules.ocr_pdf.core import (
    OcrOptions,
    build_input_pdf_from_images,
    ocr_document_to_pdf,
)
from modules.pdf_tools import core as pdf_core
from testing.pdf_tools.test_large_page_streams import write_scanned_page_pdf
from utils import image_limits


def _grey_palette() -> list[int]:
    return [level for level in range(256) for _ in range(3)]


def _write_multipage_tiff(path: Path, pages: list[Image.Image], dpi=(400, 400)):
    first, *rest = pages
    first.save(path, save_all=True, append_images=rest, dpi=dpi)


def _palette_page(size=(40, 30), palette=None) -> Image.Image:
    page = Image.new("P", size, color=200)
    page.putpalette(palette or _grey_palette())
    return page


def _stand_in_for_tesseract(image_path, output_pdf_path, **_):
    """Write what Tesseract writes: one page holding one lossless image."""
    write_scanned_page_pdf(Path(output_pdf_path), width=64, height=48)
    return True, None


def _image_filters(pdf_path: Path) -> list[str]:
    filters = []
    for page in PdfReader(str(pdf_path)).pages:
        for xobject in page["/Resources"]["/XObject"].values():
            filters.append(str(xobject.get_object()["/Filter"]))
    return filters


class OcrPageLimitTests(unittest.TestCase):
    def test_the_ocr_page_limit_admits_a_newspaper_spread(self):
        # The largest page in the batch that prompted this: 130.7 megapixels.
        self.assertGreater(image_limits.MAX_OCR_PAGE_PIXELS, 131_000_000)

    def test_the_ocr_page_limit_is_not_past_what_pillow_will_open(self):
        self.assertLessEqual(
            image_limits.MAX_OCR_PAGE_PIXELS, 2 * Image.MAX_IMAGE_PIXELS
        )

    def test_ocr_accepts_a_page_the_crop_limit_would_refuse(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "spread.png"
            Image.new("L", (10, 10), 255).save(source)

            with patch("utils.image_limits.MAX_PAGE_PIXELS", 50):
                pages = ocr_core._build_input_page_manifest([source])

            self.assertEqual(len(pages), 1)

    def test_the_crop_limit_is_unchanged(self):
        self.assertEqual(image_limits.MAX_PAGE_PIXELS, 40_000_000)


class DocumentBudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = []
        for number in (1, 2):
            page = self.root / f"volume_{number:04d}.png"
            Image.new("L", (10, 10), 255).save(page)
            self.files.append(page)

    def test_page_at_a_time_ocr_has_no_whole_document_budget(self):
        output = self.root / "PDFs" / "volume.pdf"

        # Two 100-pixel pages against a 150-pixel budget.
        with patch("modules.ocr_pdf.core.MAX_DOCUMENT_PIXELS", 150), \
             patch(
                 "modules.ocr_pdf.core._run_tesseract_page_pdf",
                 side_effect=_stand_in_for_tesseract,
             ):
            result = ocr_document_to_pdf(
                self.files, output, "volume",
                options=OcrOptions(save_pdfa=False, skip_messy=False),
            )

        self.assertTrue(result.succeeded, result.error)
        self.assertEqual(len(PdfReader(str(output)).pages), 2)

    def test_the_all_at_once_build_keeps_its_budget(self):
        with patch("modules.ocr_pdf.core.MAX_DOCUMENT_PIXELS", 150):
            success, error = build_input_pdf_from_images(
                self.files, self.root / "input.pdf"
            )

        self.assertFalse(success)
        self.assertIn("Document exceeds", error)

    def test_the_page_count_limit_still_applies(self):
        with patch("modules.ocr_pdf.core.MAX_DOCUMENT_PAGES", 1):
            with self.assertRaises(ValueError) as raised:
                ocr_core._build_input_page_manifest(self.files)

        self.assertIn("page processing limit", str(raised.exception))


class MaterializedPageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _materialize_first_page(self, pages: list[Image.Image]) -> Image.Image:
        source = self.root / "volume_0001.tif"
        _write_multipage_tiff(source, pages)
        manifest = ocr_core._build_input_page_manifest([source])
        image_path, error = ocr_core._materialize_manifest_page(
            manifest[0], self.root, 1
        )
        self.assertIsNone(error)
        image = Image.open(image_path)
        self.addCleanup(image.close)
        return image

    def test_a_grey_palette_page_stays_one_channel(self):
        image = self._materialize_first_page([_palette_page(), _palette_page()])

        self.assertEqual(image.mode, "L")
        self.assertEqual(image.getpixel((0, 0)), 200)

    def test_a_colour_palette_page_keeps_its_colour(self):
        palette = _grey_palette()
        palette[200 * 3:200 * 3 + 3] = [200, 30, 30]

        image = self._materialize_first_page(
            [_palette_page(palette=palette), _palette_page(palette=palette)]
        )

        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.getpixel((0, 0)), (200, 30, 30))

    def test_a_bilevel_page_stays_bilevel(self):
        page = Image.new("1", (40, 30), 1)

        image = self._materialize_first_page([page, page.copy()])

        self.assertEqual(image.mode, "1")

    def test_the_page_keeps_its_resolution(self):
        # Without it Tesseract assumed 70 DPI: a 30-inch spread scanned at
        # 400 DPI became a 170-inch PDF page.
        image = self._materialize_first_page([_palette_page(), _palette_page()])

        horizontal, vertical = image.info["dpi"]
        self.assertAlmostEqual(horizontal, 400, delta=1)
        self.assertAlmostEqual(vertical, 400, delta=1)


class PageShrinkTests(unittest.TestCase):
    """Each page is recompressed as it is made, not all of them at the merge."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = []
        for number in (1, 2, 3):
            page = self.root / f"volume_{number:04d}.png"
            Image.new("L", (64, 48), 255).save(page)
            self.files.append(page)
        self.output = self.root / "volume.pdf"

    def _run(self, **options):
        seen = {}
        real_merge = ocr_core.merge_page_pdfs
        real_recompress = pdf_core._recompress_page_images

        def watching_merge(page_pdfs, *args, **kwargs):
            seen["filters_at_merge"] = [
                name for pdf in page_pdfs for name in _image_filters(pdf)
            ]
            seen["images_already_reduced"] = kwargs.get("images_already_reduced")
            return real_merge(page_pdfs, *args, **kwargs)

        with patch(
            "modules.ocr_pdf.core._run_tesseract_page_pdf",
            side_effect=_stand_in_for_tesseract,
        ), patch(
            "modules.ocr_pdf.core.merge_page_pdfs", side_effect=watching_merge
        ), patch(
            "modules.pdf_tools.core._recompress_page_images",
            side_effect=real_recompress,
        ) as recompress:
            result = ocr_core._run_tesseract_document_workflow(
                self.files, self.output, **options
            )

        seen["recompress_calls"] = recompress.call_count
        return result, seen

    def test_pages_reach_the_merge_already_recompressed(self):
        result, seen = self._run(compression_profile_key="balanced")

        self.assertTrue(result.succeeded, result.error)
        self.assertEqual(seen["filters_at_merge"], ["/DCTDecode"] * 3)
        self.assertEqual(_image_filters(self.output), ["/DCTDecode"] * 3)

    def test_each_image_is_recompressed_exactly_once(self):
        _, seen = self._run(compression_profile_key="balanced")

        self.assertTrue(seen["images_already_reduced"])
        self.assertEqual(seen["recompress_calls"], 3)

    def test_the_lossless_profile_leaves_page_images_alone(self):
        result, seen = self._run(compression_profile_key="light")

        self.assertTrue(result.succeeded, result.error)
        self.assertEqual(seen["filters_at_merge"], ["/FlateDecode"] * 3)
        self.assertEqual(seen["recompress_calls"], 0)

    def test_reduction_switched_off_leaves_page_images_alone(self):
        result, seen = self._run(reduce_size_enabled=False)

        self.assertTrue(result.succeeded, result.error)
        self.assertEqual(_image_filters(self.output), ["/FlateDecode"] * 3)

    def test_a_page_that_cannot_be_shrunk_is_kept(self):
        with patch(
            "modules.ocr_pdf.core.reduce_pdf_size",
            side_effect=RuntimeError("cannot read page"),
        ):
            result, _ = self._run(compression_profile_key="balanced")

        self.assertTrue(result.succeeded, result.error)
        self.assertEqual(len(PdfReader(str(self.output)).pages), 3)
        self.assertEqual(_image_filters(self.output), ["/FlateDecode"] * 3)


if __name__ == "__main__":
    unittest.main()
