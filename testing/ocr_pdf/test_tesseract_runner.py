"""
Running Tesseract on one page must not depend on how much Tesseract prints.

Tesseract's output used to go to pipes that nothing read until the process had
exited. A damaged page prints a warning per unreadable line; once those filled
the pipe Tesseract blocked on its next write, never exited, and the OCR job sat
on that page until someone cancelled it.

The stand-in for Tesseract here is the Python interpreter: the runner calls
`<tesseract> <image> <output base> -l <lang> pdf`, so pointing it at Python and
passing a script as the "image" runs that script with the same arguments on
every platform the suite runs on.
"""

from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

APP_ROOT = Path(__file__).resolve().parents[2]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from modules.ocr_pdf.core import _run_tesseract_page_pdf

# About 1 MB, far more than any pipe holds.
NOISY_LINES = 20_000

NOISY_SUCCESS = f"""
import sys
for _ in range({NOISY_LINES}):
    sys.stderr.write("Image too small to scale!! (2x36 vs min width of 3)\\n")
with open(sys.argv[1] + ".pdf", "wb") as target:
    target.write(b"%PDF-1.4 stand-in")
"""

NOISY_FAILURE = f"""
import sys
for _ in range({NOISY_LINES}):
    sys.stderr.write("Error in pixClipBoxToForeground: box not within image\\n")
sys.stderr.write("Error during processing.\\n")
sys.exit(1)
"""


class TesseractRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def _run(self, script_text: str, timeout: float = 60.0):
        script = self.root / "stand_in.py"
        script.write_text(script_text, encoding="utf-8")
        output_pdf = self.root / "page_0001.pdf"
        result = {}

        def work():
            with patch(
                "modules.ocr_pdf.core.detect_tesseract_path",
                return_value=Path(sys.executable),
            ):
                result["value"] = _run_tesseract_page_pdf(script, output_pdf)

        # A daemon thread, so a regression fails this test instead of hanging
        # the whole suite.
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(timeout)
        self.assertFalse(
            worker.is_alive(),
            "Tesseract runner never returned: its output was not being drained.",
        )
        return result["value"], output_pdf

    def test_a_page_that_prints_a_megabyte_of_warnings_still_finishes(self):
        (ok, error), output_pdf = self._run(NOISY_SUCCESS)

        self.assertTrue(ok, error)
        self.assertIsNone(error)
        self.assertTrue(output_pdf.exists())

    def test_a_noisy_failure_reports_the_end_of_the_output(self):
        (ok, error), _ = self._run(NOISY_FAILURE)

        self.assertFalse(ok)
        # The last lines say what went wrong; the megabyte before them does not
        # belong in the activity log or the error report.
        self.assertIn("Error during processing.", error)
        self.assertLess(len(error), 5_000)

    def test_a_quiet_failure_reports_the_exit_code(self):
        (ok, error), _ = self._run("import sys\nsys.exit(3)\n")

        self.assertFalse(ok)
        self.assertEqual(error, "Tesseract exited with code 3")


if __name__ == "__main__":
    unittest.main()
