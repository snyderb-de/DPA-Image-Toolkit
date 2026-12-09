"""
A PC that looks too small for a job's largest page is told before the job runs.

OCR of a 130-megapixel newspaper spread needs well over a gigabyte at its peak.
A batch of such pages runs for hours, so the time to say a PC may not manage it
is at the start. The warning never stops a job: the figure is an estimate.
"""

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from modules.ocr_pdf import core as ocr_core
from modules.ocr_pdf.core import (
    OCR_BYTES_PER_SAMPLE,
    find_largest_ocr_page,
    group_ocr_input_files,
    ocr_memory_warning,
)
from utils import system_memory
from utils.worker import OcrPdfWorker

GIGABYTE = 1024 ** 3


def _grey_palette() -> list[int]:
    return [level for level in range(256) for _ in range(3)]


def _palette_page(size, palette=None) -> Image.Image:
    page = Image.new("P", size, color=200)
    page.putpalette(palette or _grey_palette())
    return page


class LargestPageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _documents(self):
        return group_ocr_input_files(self.root)

    def test_the_largest_page_is_found_inside_a_multipage_file(self):
        Image.new("L", (100, 100), 255).save(self.root / "small_0001.png")
        _palette_page((40, 30)).save(
            self.root / "volume_0001.tif",
            save_all=True,
            append_images=[_palette_page((400, 300)), _palette_page((50, 50))],
        )

        largest = find_largest_ocr_page(self._documents())

        self.assertEqual(largest["file"], "volume_0001.tif")
        self.assertEqual(largest["page_number"], 2)
        self.assertEqual(largest["page_count"], 3)
        self.assertEqual(largest["pixels"], 120_000)

    def test_a_grey_palette_page_counts_one_sample_a_pixel(self):
        _palette_page((400, 300)).save(self.root / "grey_0001.tif")

        self.assertEqual(find_largest_ocr_page(self._documents())["samples"], 120_000)

    def test_a_colour_page_counts_three_samples_a_pixel(self):
        palette = _grey_palette()
        palette[3:6] = [200, 30, 30]
        _palette_page((400, 300), palette).save(self.root / "tinted_0001.tif")
        Image.new("RGB", (100, 100)).save(self.root / "colour_0001.png")

        largest = find_largest_ocr_page(self._documents())

        self.assertEqual(largest["file"], "tinted_0001.tif")
        self.assertEqual(largest["samples"], 360_000)

    def test_pages_are_sized_without_being_decoded(self):
        _palette_page((400, 300)).save(
            self.root / "volume_0001.tif",
            save_all=True,
            append_images=[_palette_page((400, 300))],
        )

        with patch.object(
            Image.Image, "load", side_effect=AssertionError("page was decoded")
        ):
            largest = find_largest_ocr_page(self._documents())

        self.assertEqual(largest["samples"], 120_000)

    def test_an_unreadable_file_is_left_for_ocr_to_report(self):
        Image.new("L", (100, 100), 255).save(self.root / "good_0001.png")
        documents = self._documents()
        documents.append({"name": "gone", "files": [self.root / "gone_0001.png"]})

        self.assertEqual(find_largest_ocr_page(documents)["file"], "good_0001.png")

    def test_no_documents_means_no_largest_page(self):
        self.assertIsNone(find_largest_ocr_page([]))


class MemoryWarningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # 1,000,000 grey pixels: needs OCR_BYTES_PER_SAMPLE megabytes.
        _palette_page((1000, 500)).save(
            self.root / "gazette_0001.tif",
            save_all=True,
            append_images=[_palette_page((1000, 1000))],
        )
        self.documents = group_ocr_input_files(self.root)
        self.needed = 1_000_000 * OCR_BYTES_PER_SAMPLE

    def test_a_page_that_fits_raises_no_warning(self):
        self.assertIsNone(ocr_memory_warning(self.documents, self.needed))

    def test_a_page_that_does_not_fit_names_itself_and_both_figures(self):
        with patch.object(ocr_core, "OCR_BYTES_PER_SAMPLE", 3 * 1024):
            warning = ocr_memory_warning(self.documents, 2 * GIGABYTE)

        self.assertIn("1 megapixels", warning)
        self.assertIn("gazette_0001.tif, page 2", warning)
        self.assertIn("needs about 2.9 GB", warning)
        self.assertIn("has 2.0 GB free", warning)

    def test_unknown_free_memory_raises_no_warning(self):
        with patch.object(ocr_core, "available_memory_bytes", return_value=None):
            self.assertIsNone(ocr_memory_warning(self.documents))

    def test_free_memory_is_read_from_the_pc_when_not_given(self):
        with patch.object(ocr_core, "available_memory_bytes", return_value=1):
            self.assertIn("Low memory", ocr_memory_warning(self.documents))

    def test_the_estimate_covers_a_measured_newspaper_spread(self):
        # 117 megapixels of grey peaked at 1.3 GB when measured.
        self.assertGreaterEqual(117_000_000 * OCR_BYTES_PER_SAMPLE, 1.3 * 1000 ** 3)


class WorkerMemoryWarningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        Image.new("L", (200, 200), 255).save(self.root / "packet_0001.png")

    def _run(self, available):
        worker = OcrPdfWorker(self.root, self.root / "PDFs", save_pdfa=False)
        statuses = []
        worker.status_callback = statuses.append
        with patch.object(
            ocr_core, "available_memory_bytes", return_value=available
        ), patch.object(
            OcrPdfWorker, "_ocr_one", side_effect=RuntimeError("not under test")
        ):
            worker.run()
        return worker, statuses

    def test_the_job_is_warned_before_its_first_document(self):
        worker, statuses = self._run(available=1)

        warnings = [line for line in statuses if line.startswith("Low memory")]
        self.assertEqual(len(warnings), 1)
        self.assertIn(warnings[0], worker.results.notes)
        first_document = next(
            index for index, line in enumerate(statuses) if "packet" in line
            and not line.startswith("Low memory")
        )
        self.assertLess(statuses.index(warnings[0]), first_document)

    def test_a_pc_with_room_is_not_warned(self):
        worker, statuses = self._run(available=64 * GIGABYTE)

        self.assertFalse([line for line in statuses if line.startswith("Low memory")])
        self.assertFalse([n for n in worker.results.notes if n.startswith("Low memory")])


class AvailableMemoryTests(unittest.TestCase):
    def test_the_answer_is_a_positive_count_or_unknown(self):
        available = system_memory.available_memory_bytes()

        self.assertTrue(available is None or available > 0)

    @unittest.skipUnless(os.name == "nt", "reads the Windows memory status")
    def test_windows_reports_its_free_memory(self):
        # The release target. CI runs here, so this is where the call into
        # the operating system is actually proven.
        available = system_memory.available_memory_bytes()

        self.assertIsInstance(available, int)
        self.assertGreater(available, 64 * 1024 ** 2)

    def test_a_failed_reading_is_unknown_not_an_error(self):
        with patch.object(
            system_memory, "_posix_available_bytes", side_effect=OSError("no")
        ), patch.object(
            system_memory, "_windows_available_bytes", side_effect=OSError("no")
        ):
            self.assertIsNone(system_memory.available_memory_bytes())

    def test_a_reading_of_zero_is_unknown(self):
        with patch.object(
            system_memory, "_posix_available_bytes", return_value=0
        ), patch.object(system_memory, "_windows_available_bytes", return_value=0):
            self.assertIsNone(system_memory.available_memory_bytes())


if __name__ == "__main__":
    unittest.main()
