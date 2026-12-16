"""
The quality precheck must score a page the same way without copying it.

The precheck measured contrast, focus, ink coverage and edge density with
whole-page float64 and boolean arrays. On a 117-megapixel newspaper spread that
was 3 GB for one page. It now takes the two expensive measurements a band of
rows at a time. These tests hold the scores to the original whole-page
arithmetic, so the cheaper route cannot move a page across a flagging
threshold.
"""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from modules.ocr_pdf import core as ocr_core
from modules.ocr_pdf.core import assess_ocr_readiness


def _reference_measurements(image: np.ndarray) -> dict:
    """The original whole-page arithmetic, kept here as the yardstick."""
    _, thresholded = cv2.threshold(
        image, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
    )
    return {
        "contrast": float(image.std()),
        "blur_score": float(cv2.Laplacian(image, cv2.CV_64F).var()),
        "foreground_ratio": float((thresholded > 0).mean()),
        "edge_density": float((cv2.Canny(image, 60, 180) > 0).mean()),
    }


def _pages() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(1794)
    size = (1400, 1100)

    text = np.full(size, 235, dtype=np.uint8)
    for top in range(80, size[0] - 80, 44):
        text[top:top + 14, 90:size[1] - 90] = 25
    text = np.clip(
        text.astype(np.int16) + rng.integers(-12, 13, size), 0, 255
    ).astype(np.uint8)

    return {
        "text": text,
        "noise": rng.integers(0, 256, size, dtype=np.uint8),
        "blank": np.full(size, 250, dtype=np.uint8),
        "soft": cv2.GaussianBlur(text, (0, 0), 6),
        "dark": np.clip(text.astype(np.int16) - 190, 0, 255).astype(np.uint8),
    }


class PrecheckScoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _assess(self, pixels: np.ndarray) -> dict:
        path = self.root / "page.png"
        Image.fromarray(pixels, mode="L").save(path)
        return assess_ocr_readiness(path)

    def test_measurements_match_the_original_arithmetic(self):
        for name, pixels in _pages().items():
            with self.subTest(page=name):
                expected = _reference_measurements(pixels)
                result = self._assess(pixels)

                self.assertEqual(result["contrast"], round(expected["contrast"], 2))
                self.assertEqual(
                    result["blur_score"], round(expected["blur_score"], 2)
                )
                self.assertEqual(
                    result["foreground_ratio"],
                    round(expected["foreground_ratio"], 4),
                )
                self.assertEqual(
                    result["edge_density"], round(expected["edge_density"], 4)
                )

    def test_the_fixture_pages_cover_both_verdicts(self):
        verdicts = {name: self._assess(pixels)["skip"] for name, pixels in _pages().items()}

        self.assertFalse(verdicts["text"])
        self.assertTrue(verdicts["blank"])

    def test_banded_measurements_match_the_original_arithmetic(self):
        # 1100 columns, so 55,000 pixels is 50 rows a band: 28 bands a page.
        # The halo is cut to match, so the seams are really exercised.
        for name, pixels in _pages().items():
            with self.subTest(page=name):
                expected = _reference_measurements(pixels)
                with patch.object(ocr_core, "PRECHECK_BAND_PIXELS", 55_000), \
                     patch.object(ocr_core, "PRECHECK_EDGE_HALO_ROWS", 16):
                    result = self._assess(pixels)

                # Sums add up across bands, so these three are exact.
                self.assertEqual(result["contrast"], round(expected["contrast"], 2))
                self.assertEqual(
                    result["blur_score"], round(expected["blur_score"], 2)
                )
                self.assertEqual(
                    result["foreground_ratio"],
                    round(expected["foreground_ratio"], 4),
                )
                # An edge is kept or dropped by what it connects to, which can
                # lie past a band's halo. The one rule that reads this figure
                # compares it with 0.18.
                self.assertAlmostEqual(
                    result["edge_density"], expected["edge_density"], delta=0.002
                )

    def test_no_measurement_works_on_more_than_a_band(self):
        pixels = _pages()["text"]
        band_rows, halo = 50, 16
        real_laplacian, real_canny = cv2.Laplacian, cv2.Canny
        seen = {"laplacian": [], "canny": []}

        def watching_laplacian(image, depth, *args, **kwargs):
            seen["laplacian"].append((image.shape[0], depth))
            return real_laplacian(image, depth, *args, **kwargs)

        def watching_canny(image, *args, **kwargs):
            seen["canny"].append(image.shape[0])
            return real_canny(image, *args, **kwargs)

        with patch.object(ocr_core, "PRECHECK_BAND_PIXELS", band_rows * pixels.shape[1]), \
             patch.object(ocr_core, "PRECHECK_EDGE_HALO_ROWS", halo), \
             patch.object(ocr_core.cv2, "Laplacian", side_effect=watching_laplacian), \
             patch.object(ocr_core.cv2, "Canny", side_effect=watching_canny):
            self._assess(pixels)

        self.assertEqual(len(seen["laplacian"]), pixels.shape[0] // band_rows)
        self.assertLessEqual(max(rows for rows, _ in seen["laplacian"]), band_rows + 2)
        self.assertLessEqual(max(seen["canny"]), band_rows + 2 * halo)
        # 16-bit, not float64: a quarter of the memory, and exact.
        self.assertEqual({depth for _, depth in seen["laplacian"]}, {cv2.CV_16S})

    def test_a_page_narrower_than_one_band_is_measured_whole(self):
        pixels = _pages()["text"]
        expected = _reference_measurements(pixels)

        result = self._assess(pixels)

        self.assertEqual(result["edge_density"], round(expected["edge_density"], 4))


if __name__ == "__main__":
    unittest.main()
