"""
OCR-to-PDF core module.

This module scans one selected folder of image files, groups sequence-based page
sets into documents, OCRs each document, and writes searchable PDFs into a
single output folder.
"""

from __future__ import annotations

import importlib.util
import inspect
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from modules import grouping

import cv2
import numpy as np
from PIL import Image

from utils.dependencies import Dependency, DependencySet, module_available
from utils.outcome import Outcome
from utils import image_limits
from utils.image_limits import MAX_DOCUMENT_PAGES, MAX_DOCUMENT_PIXELS
from utils.pdf_limits import scanned_page_limits
from utils.system_memory import available_memory_bytes

from modules.pdf_tools.compression_profiles import (
    DEFAULT_PROFILE_KEY,
    get_profile_config,
)
from modules.pdf_tools.core import optimize_pdf_writer, reduce_pdf_size


SUPPORTED_IMAGE_SUFFIXES = (
    ".tif",
    ".tiff",
    ".jpg",
    ".jpeg",
    ".png",
    ".bmp",
)

DEFAULT_IMAGE_DPI = 300


def _get_image_frame_count(image_path: str | Path) -> int:
    """
    Return the number of image frames/pages in a source file.
    """
    try:
        with Image.open(image_path) as image:
            frame_count = int(getattr(image, "n_frames", 1) or 1)
            return max(1, frame_count)
    except Exception:
        return 1


def _check_ocr_page(image: Image.Image, source: str | Path) -> int:
    """Refuse a page larger than OCR can hold. Return its pixel count."""
    return image_limits.check_image_page(
        image, source, image_limits.MAX_OCR_PAGE_PIXELS
    )


def _build_input_page_manifest(
    input_files: list[Path],
    max_document_pixels: Optional[int] = None,
) -> list[dict]:
    """
    Expand source files into ordered OCR input pages.

    Multi-page TIFF files are expanded into one manifest entry per interior page.

    `max_document_pixels` is for a caller about to hold every page in memory at
    once. Page-at-a-time OCR leaves it unset: it is bounded by the page limit
    and the page count, and a real document is far larger than any budget that
    would protect an all-at-once build.
    """
    pages = []
    total_pixels = 0
    for source_path in input_files:
        source_path = Path(source_path)
        with Image.open(source_path) as image:
            frame_count = max(1, int(getattr(image, "n_frames", 1) or 1))
            if len(pages) + frame_count > MAX_DOCUMENT_PAGES:
                raise ValueError(
                    f"Document exceeds the {MAX_DOCUMENT_PAGES}-page processing limit"
                )
            for frame_index in range(frame_count):
                image.seek(frame_index)
                total_pixels += _check_ocr_page(image, source_path)
                if (
                    max_document_pixels is not None
                    and total_pixels > max_document_pixels
                ):
                    raise ValueError(
                        f"Document exceeds the {max_document_pixels:,}-pixel processing limit"
                    )
                display_name = (
                    f"{source_path.name} [page {frame_index + 1}/{frame_count}]"
                    if frame_count > 1
                    else source_path.name
                )
                pages.append(
                    {
                        "source_path": source_path,
                        "source_name": source_path.name,
                        "frame_index": frame_index,
                        "source_page_count": frame_count,
                        "display_name": display_name,
                    }
                )
    return pages


def _narrowest_page_mode(image: Image.Image) -> str:
    """
    Return the smallest Pillow mode that keeps every sample of a page.

    Scanners write greyscale pages as 8-bit palette images. Expanding those to
    RGB triples the page for nothing: three identical channels to OCR, to embed
    and to recompress.
    """
    if image.mode in ("1", "L"):
        return image.mode
    if image.mode == "P":
        palette = image.getpalette() or []
        if all(
            palette[i] == palette[i + 1] == palette[i + 2]
            for i in range(0, len(palette) - 2, 3)
        ):
            return "L"
    return "RGB"


def _load_manifest_page(
    page: dict,
    *,
    keep_narrow_mode: bool,
    remaining_pixels: Optional[int] = None,
) -> Image.Image:
    source_path = Path(page["source_path"])
    frame_index = int(page.get("frame_index", 0))
    try:
        with Image.open(source_path) as image:
            if frame_index:
                image.seek(frame_index)
            pixels = _check_ocr_page(image, source_path)
            if remaining_pixels is not None and pixels > remaining_pixels:
                raise ValueError(
                    f"Document exceeds the {MAX_DOCUMENT_PIXELS:,}-pixel processing limit"
                )
            mode = _narrowest_page_mode(image) if keep_narrow_mode else "RGB"
            # convert() returns an image of its own, so it outlives the file.
            output = image.convert(mode)
            dpi = image.info.get("dpi")
            if dpi:
                output.info["dpi"] = dpi
            return output
    except Exception as exc:
        raise RuntimeError(f"Failed to load page '{page.get('display_name', source_path.name)}': {exc}") from exc


def _load_manifest_page_rgb(
    page: dict, remaining_pixels: Optional[int] = None
) -> Image.Image:
    """
    Load one manifest page as an RGB PIL image.

    `remaining_pixels` is what is left of a document budget, for a caller that
    keeps every loaded page.
    """
    return _load_manifest_page(
        page, keep_narrow_mode=False, remaining_pixels=remaining_pixels
    )


def _load_manifest_page_for_ocr(page: dict) -> Image.Image:
    """Load one manifest page in the narrowest mode that loses nothing."""
    return _load_manifest_page(page, keep_narrow_mode=True)


def _load_manifest_page_grayscale(page: dict) -> Optional[np.ndarray]:
    """
    Load one manifest page as a grayscale NumPy array for OCR quality checks.
    """
    source_path = Path(page["source_path"])
    frame_index = int(page.get("frame_index", 0))

    try:
        with Image.open(source_path) as image:
            if frame_index:
                image.seek(frame_index)
            _check_ocr_page(image, source_path)
            grayscale = image.convert("L")
        # The source is closed, and its decoded page freed, before the array
        # copy is made: one fewer whole page held at the peak.
        return np.array(grayscale)
    except Exception:
        return None


def _normalize_suffixes(extensions=None) -> tuple[str, ...]:
    if not extensions:
        return SUPPORTED_IMAGE_SUFFIXES

    normalized = []
    for extension in extensions:
        value = str(extension).strip().lower()
        if not value:
            continue
        if value.startswith("*."):
            value = value[1:]
        elif not value.startswith("."):
            value = f".{value.lstrip('*')}"
        normalized.append(value)

    return tuple(dict.fromkeys(normalized)) or SUPPORTED_IMAGE_SUFFIXES


def _natural_sort_key(value: str) -> list[object]:
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", value)
    ]


def extract_ocr_group_name(filename: str | Path) -> str:
    """
    Return the document group name for a scan filename.

    Files ending with a page sequence are grouped by the text before it; other
    files keep their full stem. See modules/grouping.py for the shared rule.
    """
    return grouping.group_name(filename)


def extract_ocr_sequence_number(filename: str | Path) -> Optional[int]:
    """
    Return the trailing page sequence for a scan filename, of any width.
    """
    return grouping.sequence_number(Path(filename).name)


def detect_tesseract_path(explicit_path: Optional[str | Path] = None) -> Optional[Path]:
    """
    Locate the Tesseract executable.
    """
    candidate_paths = []

    if explicit_path:
        candidate_paths.append(Path(explicit_path).expanduser())

    which_path = shutil.which("tesseract")
    if which_path:
        candidate_paths.append(Path(which_path))

    for env_var, parts in (
        ("LOCALAPPDATA", ("Programs", "Tesseract-OCR", "tesseract.exe")),
        ("PROGRAMFILES", ("Tesseract-OCR", "tesseract.exe")),
        ("PROGRAMFILES(X86)", ("Tesseract-OCR", "tesseract.exe")),
    ):
        base = os.environ.get(env_var)
        if base:
            candidate_paths.append(Path(base).joinpath(*parts))

    seen = set()
    for path in candidate_paths:
        resolved = Path(path).expanduser()
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        if resolved.is_file():
            return resolved

    return None


def detect_ocrmypdf_module() -> bool:
    """
    Check whether OCRmyPDF is importable in the current Python environment.
    """
    return module_available("ocrmypdf")


def detect_pypdf_module() -> bool:
    """
    Check whether pypdf is importable in the current Python environment.
    """
    return module_available("pypdf")


def list_tesseract_languages(
    tesseract_path: Optional[str | Path] = None,
) -> list[str]:
    """
    Return installed Tesseract language codes when available.
    """
    import subprocess

    resolved_path = detect_tesseract_path(tesseract_path)
    if not resolved_path:
        return []

    kwargs = {
        "capture_output": True,
        "text": True,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        result = subprocess.run(
            [str(resolved_path), "--list-langs"],
            **kwargs,
        )
    except OSError:
        return []

    if result.returncode != 0:
        return []

    lines = []
    for line in result.stdout.splitlines():
        value = line.strip()
        if not value or value.lower().startswith("list of available languages"):
            continue
        lines.append(value)

    return lines


def _requested_languages(language: str) -> list[str]:
    """The language codes asked for. "eng+deu" is two."""
    return [part.strip() for part in str(language).split("+") if part.strip()]


def ocr_dependencies(
    language: str = "eng",
    tesseract_path: Optional[str | Path] = None,
    require_pdfa: bool = True,
) -> DependencySet:
    """Probe what OCR to PDF needs.

    Not every dependency is an importable module: Tesseract is a binary found
    on PATH or in the standard Windows location, and a language pack is a file
    Tesseract itself reports. Each carries the message shown when it is the
    reason a job cannot start, because "Tesseract OCR is missing" is not enough
    to act on without saying where the toolkit looked.

    OCRmyPDF is optional. Without it the toolkit still produces a searchable
    PDF, just not PDF/A, so it never blocks a start.
    """
    resolved_tesseract = detect_tesseract_path(tesseract_path)
    installed = list_tesseract_languages(resolved_tesseract) if resolved_tesseract else []
    requested = _requested_languages(language) or ["eng"]
    missing_languages = [
        code for code in requested if installed and code not in installed
    ]

    installed_preview = ", ".join(installed[:12])
    if len(installed) > 12:
        installed_preview += ", ..."

    dependencies = [
        Dependency(
            label="Tesseract OCR",
            ok=bool(resolved_tesseract),
            detail=(
                str(resolved_tesseract) if resolved_tesseract
                else "Required for searchable PDF output"
            ),
            blocks=(
                "Tesseract OCR was not found. Install Tesseract and ensure "
                "'tesseract' is available on PATH, or install it in the "
                "standard Windows Tesseract-OCR location."
            ),
        ),
        Dependency(
            label="OCR Language",
            ok=bool(resolved_tesseract) and not missing_languages,
            detail=(
                f"Language ready: {'+'.join(requested)}"
                if resolved_tesseract and not missing_languages
                else (
                    f"Missing language pack: {'+'.join(missing_languages)}"
                    if resolved_tesseract and missing_languages
                    else "Requires Tesseract first"
                )
            ),
            blocks=(
                f"Tesseract is installed, but language '{'+'.join(missing_languages)}' "
                f"is not available. Installed languages: {installed_preview}"
                if missing_languages else None
            ),
        ),
        Dependency(
            label="pypdf",
            ok=detect_pypdf_module(),
            detail="Required to merge OCR page PDFs into one document",
            blocks=(
                "The Python package 'pypdf' is not installed. Install the toolkit "
                "requirements before running OCR to PDF."
            ),
        ),
    ]

    if require_pdfa:
        ocrmypdf_available = detect_ocrmypdf_module()
        dependencies.append(
            Dependency(
                label="OCRmyPDF",
                ok=ocrmypdf_available,
                detail=(
                    "Optional archival backend for PDF/A"
                    if ocrmypdf_available
                    else "Missing: PDF/A fallback unavailable on this machine"
                ),
                required=False,
            )
        )

    return DependencySet(tool_name="OCR to PDF", dependencies=tuple(dependencies))


def find_ocr_input_files(
    input_folder: str | Path,
    extensions=None,
) -> list[Path]:
    """
    Find supported top-level image files in the selected document folder.
    """
    folder = Path(input_folder)
    if not folder.is_dir():
        return []

    suffixes = _normalize_suffixes(extensions)
    files = [
        path
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in suffixes
    ]
    return sorted(files, key=lambda item: _natural_sort_key(item.name))


def get_output_pdf_path(
    input_item: str | Path,
    output_folder: str | Path,
) -> Path:
    """
    Build the output PDF path for one OCR document.
    """
    output_folder = Path(output_folder)
    raw_value = str(input_item)
    input_item = Path(input_item)

    if input_item.exists() and input_item.is_dir():
        pdf_stem = input_item.name
    elif input_item.exists() and input_item.is_file():
        pdf_stem = input_item.stem
    else:
        pdf_stem = raw_value

    return output_folder / f"{pdf_stem}.pdf"


def group_ocr_input_files(
    input_folder: str | Path,
) -> list[dict]:
    """
    Group one folder of scan images into OCR documents.

    Files ending in a page sequence are merged into one multi-page document
    ordered by that sequence. Files without one become single-page documents.
    """
    files = find_ocr_input_files(input_folder)
    if not files:
        return []

    grouped_files: dict[str, list[Path]] = {}
    single_documents: list[dict] = []

    for file_path in files:
        sequence = extract_ocr_sequence_number(file_path.name)
        if sequence is None:
            single_page_count = _get_image_frame_count(file_path)
            single_documents.append(
                {
                    "name": file_path.stem,
                    "files": [file_path],
                    "page_count": single_page_count,
                    "source_file_count": 1,
                    "is_grouped": False,
                    "first_file": file_path.name,
                    "last_file": file_path.name,
                }
            )
            continue

        group_name = extract_ocr_group_name(file_path.name)
        grouped_files.setdefault(group_name, []).append(file_path)

    documents = []
    for group_name, page_files in grouped_files.items():
        sorted_pages = sorted(
            page_files,
            key=lambda item: (
                extract_ocr_sequence_number(item.name) or 999,
                _natural_sort_key(item.name),
            ),
        )
        page_count = sum(_get_image_frame_count(path) for path in sorted_pages)
        documents.append(
            {
                "name": group_name,
                "files": sorted_pages,
                "page_count": page_count,
                "source_file_count": len(sorted_pages),
                "is_grouped": True,
                "first_file": sorted_pages[0].name,
                "last_file": sorted_pages[-1].name,
            }
        )

    documents.extend(single_documents)
    documents.sort(key=lambda item: _natural_sort_key(item["name"]))

    destinations = {}
    for document in documents:
        name = document["name"]
        key = name.casefold()
        if key in destinations:
            raise ValueError(
                f"Different inputs would write the same PDF '{name}.pdf': "
                f"{destinations[key]} and {document['first_file']}"
            )
        destinations[key] = document["first_file"]

    return documents


def summarize_ocr_documents(documents: list[dict]) -> dict:
    """
    Return summary counts for a grouped OCR job.
    """
    total_pages = sum(document["page_count"] for document in documents)
    grouped_count = sum(1 for document in documents if document["is_grouped"])
    single_count = sum(1 for document in documents if not document["is_grouped"])
    return {
        "document_count": len(documents),
        "page_count": total_pages,
        "grouped_count": grouped_count,
        "single_count": single_count,
    }


# What OCR needs at its peak, per stored sample of the largest page. Measured
# on a 117-megapixel greyscale newspaper spread: 0.9 GB for the quality
# precheck, 0.9 GB for Tesseract and 1.3 GB to reduce the page PDF. Those
# happen one after another, so the largest of them is the figure, rounded up.
# A colour page is three samples a pixel and was not measured separately.
OCR_BYTES_PER_SAMPLE = 12


def _raw_palette_is_grey(palette) -> bool:
    """
    Tell whether a palette is all greys from the file header alone.

    Image.getpalette() answers the same question but decodes the page first:
    most of a second and the page's full size in memory, for every page of a
    job that may hold hundreds.
    """
    data = bytes(getattr(palette, "palette", b"") or b"")
    rawmode = getattr(palette, "rawmode", None) or getattr(palette, "mode", None)
    if not data or len(data) % 3:
        return False
    if rawmode == "RGB;L":  # three planes: every red, every green, every blue
        third = len(data) // 3
        return data[:third] == data[third:2 * third] == data[2 * third:]
    if rawmode == "RGB":
        return data[0::3] == data[1::3] == data[2::3]
    return False


def _page_sample_count(image: Image.Image) -> int:
    """Samples OCR will hold for this page, read without decoding it."""
    width, height = image.size
    if image.mode in ("1", "L"):
        channels = 1
    elif image.mode == "P" and _raw_palette_is_grey(image.palette):
        channels = 1
    else:
        channels = 3
    return width * height * channels


def find_largest_ocr_page(documents: list[dict]) -> Optional[dict]:
    """
    Find the page of a grouped OCR job that will need the most memory.

    Reads headers only. A file that cannot be opened is left for OCR itself to
    report; it is not this function's business to fail the job.
    """
    largest = None
    for document in documents:
        for source_path in document.get("files", []):
            try:
                with Image.open(source_path) as image:
                    frame_count = max(1, int(getattr(image, "n_frames", 1) or 1))
                    for frame_index in range(frame_count):
                        image.seek(frame_index)
                        samples = _page_sample_count(image)
                        if largest is None or samples > largest["samples"]:
                            width, height = image.size
                            largest = {
                                "samples": samples,
                                "pixels": width * height,
                                "file": Path(source_path).name,
                                "page_number": frame_index + 1,
                                "page_count": frame_count,
                            }
            except Exception:
                continue
    return largest


def _format_gigabytes(byte_count: int) -> str:
    return f"{byte_count / 1024 ** 3:.1f} GB"


def ocr_memory_warning(
    documents: list[dict],
    available_bytes: Optional[int] = None,
) -> Optional[str]:
    """
    Say so, before the job starts, when its largest page may not fit in memory.

    Returns None when the page fits or when free memory cannot be read. This
    never stops a job: the figure is an estimate, and Windows can page.
    """
    if available_bytes is None:
        available_bytes = available_memory_bytes()
    if not available_bytes:
        return None

    largest = find_largest_ocr_page(documents)
    if largest is None:
        return None

    needed_bytes = largest["samples"] * OCR_BYTES_PER_SAMPLE
    if needed_bytes <= available_bytes:
        return None

    where = largest["file"]
    if largest["page_count"] > 1:
        where = f"{where}, page {largest['page_number']}"
    megapixels = largest["pixels"] / 1_000_000
    return (
        f"Low memory: the largest page ({megapixels:.0f} megapixels, {where}) "
        f"needs about {_format_gigabytes(needed_bytes)} and this PC has "
        f"{_format_gigabytes(available_bytes)} free. OCR may be slow or fail. "
        "Close other programs before a long run."
    )


def get_image_dpi(image_path: str | Path, fallback_dpi: int = DEFAULT_IMAGE_DPI) -> int:
    """
    Read image DPI metadata and return a credible integer DPI value.
    """
    try:
        with Image.open(image_path) as image:
            dpi = image.info.get("dpi")
    except Exception:
        return fallback_dpi

    value = None
    if isinstance(dpi, tuple) and dpi:
        value = dpi[0]
    elif isinstance(dpi, (int, float)):
        value = dpi

    try:
        value = int(round(float(value)))
    except (TypeError, ValueError):
        return fallback_dpi

    if 72 <= value <= 1200:
        return value
    return fallback_dpi


# The two costly precheck measurements work on this many pixels at a time, so
# their working memory follows the band and not the page.
PRECHECK_BAND_PIXELS = 16_000_000

# Extra rows given to edge detection on each side of a band. An edge is kept
# or dropped by what it connects to; with this much context the banded count
# matched the whole-page count exactly on every newspaper spread it was tried
# against.
PRECHECK_EDGE_HALO_ROWS = 64


def _measure_page_quality(image: np.ndarray) -> tuple[float, float, float, float]:
    """
    Return contrast, focus, ink coverage and edge density for one grey page.

    Written as image.std(), Laplacian(CV_64F).var() and (mask > 0).mean(),
    these copied the whole page as float64 or bool several times over: 3 GB
    for one 117-megapixel spread. Here contrast and coverage are single passes
    with nothing larger than the page itself, and focus and edges are taken a
    band of rows at a time.

    Contrast, focus and coverage are the same numbers as before. Focus is a
    variance, so it is carried between bands as an exact sum and sum of
    squares; a Laplacian of 8-bit samples fits in 16 bits.
    """
    height, width = image.shape[:2]
    pixel_count = image.size

    _, contrast_std = cv2.meanStdDev(image)
    contrast = float(contrast_std[0][0])

    _, thresholded = cv2.threshold(
        image,
        0,
        255,
        cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU,
    )
    foreground_ratio = cv2.countNonZero(thresholded) / pixel_count
    del thresholded

    band_rows = max(1, PRECHECK_BAND_PIXELS // max(width, 1))
    halo = PRECHECK_EDGE_HALO_ROWS
    laplacian_sum = 0.0
    laplacian_squares = 0.0
    edge_pixels = 0

    for top in range(0, height, band_rows):
        bottom = min(top + band_rows, height)
        rows = bottom - top

        # One row of real neighbours above and below; at the page's own top
        # and bottom the slice ends where the page does, so OpenCV pads it
        # exactly as it would the whole page.
        start, stop = max(top - 1, 0), min(bottom + 1, height)
        laplacian = cv2.Laplacian(image[start:stop], cv2.CV_16S)
        band = laplacian[top - start:top - start + rows]
        laplacian_sum += cv2.sumElems(band)[0]
        laplacian_squares += cv2.norm(band, cv2.NORM_L2SQR)
        del laplacian, band

        start, stop = max(top - halo, 0), min(bottom + halo, height)
        edges = cv2.Canny(image[start:stop], 60, 180)
        edge_pixels += cv2.countNonZero(edges[top - start:top - start + rows])
        del edges

    laplacian_mean = laplacian_sum / pixel_count
    blur_score = laplacian_squares / pixel_count - laplacian_mean ** 2
    edge_density = edge_pixels / pixel_count

    return contrast, blur_score, foreground_ratio, edge_density


def assess_ocr_readiness(
    image_path: str | Path,
    frame_index: int = 0,
) -> dict:
    """
    Estimate whether an image is likely too messy to produce useful OCR.
    """
    image_path = Path(image_path)
    image = _load_manifest_page_grayscale(
        {
            "source_path": image_path,
            "frame_index": frame_index,
        }
    )
    if image is None:
        return {
            "score": 0,
            "skip": True,
            "reasons": ["Unreadable image"],
        }

    height, width = image.shape[:2]
    short_side = min(width, height)
    contrast, blur_score, foreground_ratio, edge_density = _measure_page_quality(
        image
    )

    score = 100.0
    reasons = []

    if short_side < 900:
        score -= 20
        reasons.append("small page dimensions")
    if short_side < 600:
        score -= 20
        reasons.append("very small page dimensions")

    if contrast < 30:
        score -= 15
        reasons.append("low contrast")
    if contrast < 18:
        score -= 20
        reasons.append("very low contrast")

    if blur_score < 100:
        score -= 15
        reasons.append("soft focus")
    if blur_score < 45:
        score -= 20
        reasons.append("blurry scan")

    if foreground_ratio < 0.003:
        score -= 25
        reasons.append("almost blank page")
    elif foreground_ratio > 0.65:
        score -= 20
        reasons.append("heavy foreground coverage")

    if edge_density > 0.18 and contrast < 30:
        score -= 15
        reasons.append("high visual noise")

    severe_conditions = (
        short_side < 500
        or contrast < 12
        or blur_score < 20
        or foreground_ratio > 0.8
    )
    skip = score < 55 or severe_conditions

    return {
        "score": max(0.0, round(score, 1)),
        "skip": skip,
        "reasons": list(dict.fromkeys(reasons)),
        "width": width,
        "height": height,
        "contrast": round(contrast, 2),
        "blur_score": round(blur_score, 2),
        "foreground_ratio": round(foreground_ratio, 4),
        "edge_density": round(edge_density, 4),
    }


def assess_document_ocr_readiness(
    input_files: list[Path],
    progress_callback: Optional[Callable[[dict], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> dict:
    """
    Assess every page in the selected document folder.
    """
    flagged_pages = []
    page_scores = []
    pages = _build_input_page_manifest(input_files)

    for page_index, page in enumerate(pages, start=1):
        if should_cancel and should_cancel():
            average_score = round(sum(page_scores) / len(page_scores), 1) if page_scores else 0.0
            return {
                "page_count": len(pages),
                "average_score": average_score,
                "flagged_pages": flagged_pages,
                "should_skip": False,
                "cancelled": True,
            }

        if progress_callback:
            progress_callback(
                {
                    "event": "analyzing_page",
                    "page_current": page_index,
                    "page_total": len(pages),
                    "page_label": page["display_name"],
                }
            )

        readiness = assess_ocr_readiness(
            page["source_path"],
            frame_index=page["frame_index"],
        )
        page_scores.append(readiness["score"])
        if readiness["skip"]:
            flagged_pages.append({
                "file": page["display_name"],
                "page_index": page_index - 1,
                "page_number": page_index,
                "score": readiness["score"],
                "reasons": readiness["reasons"],
            })

    average_score = round(sum(page_scores) / len(page_scores), 1) if page_scores else 0.0

    return {
        "page_count": len(pages),
        "average_score": average_score,
        "flagged_pages": flagged_pages,
        "should_skip": len(flagged_pages) > 0,
        "cancelled": False,
    }


def _convert_image_to_pdf_page(image_path: Path) -> Image.Image:
    return _load_manifest_page_for_ocr(
        {
            "source_path": Path(image_path),
            "frame_index": 0,
            "display_name": Path(image_path).name,
        }
    )


def build_input_pdf_from_images(
    input_files: list[Path],
    output_pdf_path: str | Path,
) -> tuple[bool, Optional[str]]:
    """
    Build a temporary multi-page PDF from ordered image files.
    """
    if not input_files:
        return False, "No input files provided."

    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    # Every page is loaded and kept until the PDF is written, so this build
    # carries the whole-document budget that page-at-a-time OCR does not need.
    try:
        input_pages = _build_input_page_manifest(
            input_files, max_document_pixels=MAX_DOCUMENT_PIXELS
        )
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        return False, f"Invalid input document: {exc}"
    if not input_pages:
        return False, "No input pages found."

    pages = []
    try:
        remaining_pixels = MAX_DOCUMENT_PIXELS
        for page in input_pages:
            loaded = _load_manifest_page_rgb(page, remaining_pixels)
            remaining_pixels -= loaded.width * loaded.height
            pages.append(loaded)

        first_page, *remaining_pages = pages
        resolution = get_image_dpi(input_pages[0]["source_path"])
        first_page.save(
            output_pdf_path,
            "PDF",
            save_all=True,
            append_images=remaining_pages,
            resolution=resolution,
        )
    except Exception as exc:
        return False, f"Failed to build document PDF: {exc}"
    finally:
        for page in pages:
            try:
                page.close()
            except Exception:
                pass

    if not output_pdf_path.exists():
        return False, "Temporary document PDF was not created."

    return True, None


def _page_numbers_to_spec(page_numbers: list[int]) -> str:
    """
    Convert sorted 1-based page numbers into an OCRmyPDF page selection string.
    """
    if not page_numbers:
        return ""

    ranges = []
    start = page_numbers[0]
    end = page_numbers[0]
    for number in page_numbers[1:]:
        if number == end + 1:
            end = number
            continue
        ranges.append(f"{start}-{end}" if start != end else str(start))
        start = number
        end = number
    ranges.append(f"{start}-{end}" if start != end else str(start))
    return ",".join(ranges)


def _ocrmypdf_supports_pages_option() -> bool:
    """
    Return True when OCRmyPDF in this environment supports page selection.
    """
    try:
        import ocrmypdf
    except Exception:
        return False

    try:
        signature = inspect.signature(ocrmypdf.ocr)
    except Exception:
        return False
    return "pages" in signature.parameters


def _run_ocrmypdf(
    input_pdf_path: str | Path,
    output_pdf_path: str | Path,
    language: str = "eng",
    metadata: Optional[dict] = None,
    save_pdfa: bool = True,
    ocr_page_numbers: Optional[list[int]] = None,
) -> Outcome:
    """
    Run OCRmyPDF on the prepared document PDF.
    """
    try:
        import ocrmypdf
    except Exception as exc:
        return Outcome.fail(f"OCRmyPDF import failed: {exc}")

    output_type = "auto" if save_pdfa else "pdf"
    language_codes = [
        part.strip()
        for part in str(language).split("+")
        if part.strip()
    ] or ["eng"]

    metadata = metadata or {}
    kwargs = {
        "language": language_codes,
        "output_type": output_type,
        "progress_bar": False,
        "title": metadata.get("title") or None,
        "author": metadata.get("author") or None,
        "subject": metadata.get("subject") or None,
        "keywords": metadata.get("keywords") or None,
    }

    if save_pdfa:
        kwargs["pdfa_image_compression"] = "lossless"
        kwargs["continue_on_soft_render_error"] = True

    if ocr_page_numbers:
        page_spec = _page_numbers_to_spec(
            sorted({int(page_no) for page_no in ocr_page_numbers if int(page_no) > 0})
        )
        if page_spec:
            kwargs["pages"] = page_spec

    try:
        result = ocrmypdf.ocr(
            str(input_pdf_path),
            str(output_pdf_path),
            **kwargs,
        )
    except Exception as exc:
        return Outcome.fail(f"OCRmyPDF failed: {exc}")

    result_code = int(result) if result is not None else 0
    if result_code != 0:
        return Outcome.fail(f"OCRmyPDF returned exit code {result_code}")

    if not Path(output_pdf_path).exists():
        return Outcome.fail("OCRmyPDF completed but no PDF output was created.")

    return Outcome.ok()


# Enough for Tesseract's closing lines, which are the ones that name the
# failure. A damaged page can print a megabyte of per-line warnings first.
TESSERACT_MESSAGE_BYTES = 4000


def _read_output_tail(log, limit: int = TESSERACT_MESSAGE_BYTES) -> str:
    """Return the last `limit` bytes of a process log as stripped text."""
    size = log.seek(0, os.SEEK_END)
    truncated = size > limit
    log.seek(size - limit if truncated else 0)
    text = log.read().decode("utf-8", errors="replace")
    if truncated:
        # Drop the line the cut landed in.
        text = "[...]\n" + text.partition("\n")[2]
    return text.strip()


def _run_tesseract_page_pdf(
    image_path: str | Path,
    output_pdf_path: str | Path,
    language: str = "eng",
    tesseract_path: Optional[str | Path] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> tuple[bool, Optional[str]]:
    """
    Run Tesseract on one page image and create one searchable page PDF.
    """
    import subprocess

    resolved_tesseract = detect_tesseract_path(tesseract_path)
    if not resolved_tesseract:
        return False, "Tesseract OCR executable was not found."

    image_path = Path(image_path)
    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if output_pdf_path.exists():
        output_pdf_path.unlink()

    output_base = output_pdf_path.with_suffix("")
    cmd = [
        str(resolved_tesseract),
        str(image_path),
        str(output_base),
        "-l",
        language,
        "pdf",
    ]

    # Tesseract's output goes to a file, not a pipe. Nothing reads a pipe while
    # the loop below polls, so a page that printed enough warnings to fill one
    # left Tesseract blocked on its next write and the job stuck on that page.
    with tempfile.TemporaryFile() as output_log:
        kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": output_log,
            "stderr": subprocess.STDOUT,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            process = subprocess.Popen(cmd, **kwargs)
        except OSError as exc:
            return False, f"Failed to start Tesseract: {exc}"

        while process.poll() is None:
            if should_cancel and should_cancel():
                try:
                    process.terminate()
                    process.wait(timeout=2)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
                return False, "Operation cancelled by user."
            time.sleep(0.1)

        output_text = _read_output_tail(output_log)

    if process.returncode != 0:
        message = output_text or f"Tesseract exited with code {process.returncode}"
        return False, message

    if not output_pdf_path.exists():
        return False, "Tesseract completed but no page PDF was created."

    return True, None


def _metadata_to_pdf_keys(metadata: Optional[dict]) -> dict:
    data = metadata or {}
    mapping = {
        "/Title": data.get("title") or "",
        "/Author": data.get("author") or "",
        "/Subject": data.get("subject") or "",
        "/Keywords": data.get("keywords") or "",
    }
    return {key: value for key, value in mapping.items() if value}


def merge_page_pdfs(
    page_pdfs: list[Path],
    output_pdf_path: str | Path,
    metadata: Optional[dict] = None,
    reduce_size_enabled: bool = True,
    compression_profile_key: str = DEFAULT_PROFILE_KEY,
    progress_callback: Optional[Callable[[dict], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    images_already_reduced: bool = False,
) -> tuple[bool, Optional[str]]:
    """
    Merge searchable page PDFs into one document PDF and add document metadata.

    Every page is held in memory until the document is written. Pass
    `images_already_reduced=True` when the page PDFs were shrunk one at a time
    beforehand, so their images are not recompressed a second time here.
    """
    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        from pypdf import PdfReader, PdfWriter
    except Exception as exc:
        return False, f"pypdf import failed: {exc}"

    writer = PdfWriter()
    handles = []
    try:
        # One OCRed page is one lossless full-page image, which is routinely
        # larger than pypdf's default 75 MB stream cap.
        with scanned_page_limits():
            for page_pdf in page_pdfs:
                handle = open(page_pdf, "rb")
                handles.append(handle)
                reader = PdfReader(handle)
                for page in reader.pages:
                    writer.add_page(page)

            pdf_metadata = _metadata_to_pdf_keys(metadata)
            if pdf_metadata:
                writer.add_metadata(pdf_metadata)

            optimised = optimize_pdf_writer(
                writer,
                reduce_size_enabled=reduce_size_enabled,
                compression_profile_key=compression_profile_key,
                progress_callback=progress_callback,
                should_cancel=should_cancel,
                recompress_images=not images_already_reduced,
            )
            if optimised.was_cancelled:
                return False, "Operation cancelled by user."
            if not optimised.succeeded:
                return False, optimised.error or "PDF optimization failed."

            with open(output_pdf_path, "wb") as target:
                writer.write(target)
    except Exception as exc:
        return False, f"Failed to merge OCR page PDFs: {exc}"
    finally:
        for handle in handles:
            try:
                handle.close()
            except Exception:
                pass

    if not output_pdf_path.exists():
        return False, "Merged output PDF was not created."

    return True, None


def _materialize_manifest_page(
    page: dict,
    temp_dir: Path,
    page_index: int,
) -> tuple[Optional[Path], Optional[str]]:
    """
    Return an image path for one manifest page.

    Single-page source files can be passed through directly. Multi-page source
    files are exported into a temporary single-page image.
    """
    source_path = Path(page["source_path"])
    frame_index = int(page.get("frame_index", 0))
    source_page_count = int(page.get("source_page_count", 1))

    if source_page_count <= 1 and frame_index == 0:
        return source_path, None

    target_path = temp_dir / f"page_source_{page_index:04d}.png"
    try:
        rendered = _load_manifest_page_for_ocr(page)
        # Pillow writes a PNG's resolution only when asked. Without it
        # Tesseract assumed 70 DPI and a 30-inch spread scanned at 400 DPI
        # became a 170-inch PDF page.
        save_options = {}
        if rendered.info.get("dpi"):
            save_options["dpi"] = rendered.info["dpi"]
        rendered.save(target_path, "PNG", **save_options)
        rendered.close()
    except Exception as exc:
        return None, f"{page.get('display_name', source_path.name)}: {exc}"

    return target_path, None


def _create_image_only_page_pdf(
    image_path: str | Path,
    output_pdf_path: str | Path,
) -> tuple[bool, Optional[str]]:
    """
    Create one image-only PDF page to preserve a page with no OCR text layer.
    """
    image_path = Path(image_path)
    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if output_pdf_path.exists():
        output_pdf_path.unlink()

    page_image = None
    try:
        page_image = _convert_image_to_pdf_page(image_path)
        page_image.save(
            output_pdf_path,
            "PDF",
            resolution=get_image_dpi(image_path),
        )
    except Exception as exc:
        return False, f"Failed to create image-only PDF page: {exc}"
    finally:
        if page_image is not None:
            try:
                page_image.close()
            except Exception:
                pass

    if not output_pdf_path.exists():
        return False, "Image-only PDF page was not created."
    return True, None


def _shrink_page_pdf(
    page_pdf: Path,
    compression_profile_key: str,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> bool:
    """
    Recompress one page PDF in place. Return whether it was replaced.

    Tesseract embeds a page image losslessly: 60 to 100 MB for a newspaper
    spread. Shrinking each page as it is made means the merge holds a document
    of small pages, not every page at full size at once -- about 13 GB for a
    155-page volume.

    A page that cannot be shrunk is kept as it is; a larger PDF is better than
    losing a document that has already been OCRed.
    """
    reduced_path = page_pdf.with_name(f"{page_pdf.stem}_reduced.pdf")
    try:
        reduced = reduce_pdf_size(
            page_pdf,
            reduced_path,
            compression_profile_key=compression_profile_key,
            should_cancel=should_cancel,
        )
        if not reduced.succeeded or not reduced_path.exists():
            return False
        os.replace(reduced_path, page_pdf)
        return True
    except Exception:
        return False
    finally:
        try:
            reduced_path.unlink()
        except OSError:
            pass


def _run_tesseract_document_workflow(
    input_files: list[Path],
    output_pdf_path: str | Path,
    language: str = "eng",
    metadata: Optional[dict] = None,
    tesseract_path: Optional[str | Path] = None,
    progress_callback: Optional[Callable[[dict], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    reduce_size_enabled: bool = True,
    compression_profile_key: str = DEFAULT_PROFILE_KEY,
    skip_ocr_page_indexes: Optional[set[int]] = None,
) -> Outcome:
    """
    Create a document PDF by OCRing each page image with Tesseract and then
    merging the resulting page PDFs into one searchable PDF.
    """
    with tempfile.TemporaryDirectory(prefix="dpa-ocr-pages-") as temp_dir:
        temp_dir_path = Path(temp_dir)
        page_pdfs = []
        input_pages = _build_input_page_manifest(input_files)
        total_pages = len(input_pages)
        skip_ocr_indexes = {int(idx) for idx in (skip_ocr_page_indexes or set()) if int(idx) >= 0}
        shrink_pages = bool(
            reduce_size_enabled
            and get_profile_config(compression_profile_key).get("recompress_images")
        )
        for index, page in enumerate(input_pages, start=1):
            if should_cancel and should_cancel():
                return Outcome.abort()

            if progress_callback:
                progress_callback(
                    {
                        "event": "ocr_page",
                        "page_current": index,
                        "page_total": total_pages,
                        "page_label": page["display_name"],
                    }
                )

            image_path, image_error = _materialize_manifest_page(
                page=page,
                temp_dir=temp_dir_path,
                page_index=index,
            )
            if image_error:
                return Outcome.fail(image_error)

            page_pdf = temp_dir_path / f"page_{index:04d}.pdf"
            page_zero_index = index - 1
            if page_zero_index in skip_ocr_indexes:
                if progress_callback:
                    progress_callback(
                        {
                            "event": "skip_ocr_page",
                            "page_current": index,
                            "page_total": total_pages,
                            "page_label": page["display_name"],
                        }
                    )
                ok, error = _create_image_only_page_pdf(
                    image_path=image_path,
                    output_pdf_path=page_pdf,
                )
            else:
                ok, error = _run_tesseract_page_pdf(
                    image_path=image_path,
                    output_pdf_path=page_pdf,
                    language=language,
                    tesseract_path=tesseract_path,
                    should_cancel=should_cancel,
                )
            if not ok:
                if should_cancel and should_cancel():
                    return Outcome.abort()
                return Outcome.fail(f"{page['display_name']}: {error}")
            if shrink_pages:
                _shrink_page_pdf(page_pdf, compression_profile_key, should_cancel)
            page_pdfs.append(page_pdf)

        if should_cancel and should_cancel():
            return Outcome.abort()

        ok, error = merge_page_pdfs(
            page_pdfs=page_pdfs,
            output_pdf_path=output_pdf_path,
            metadata=metadata,
            reduce_size_enabled=reduce_size_enabled,
            compression_profile_key=compression_profile_key,
            progress_callback=progress_callback,
            should_cancel=should_cancel,
            images_already_reduced=shrink_pages,
        )
        if not ok:
            if should_cancel and should_cancel():
                return Outcome.abort()
            return Outcome.fail(error)

    return Outcome.ok()


def _build_document_metadata(
    document_name: str,
    metadata: Optional[dict] = None,
) -> dict:
    """
    Build PDF metadata for one output document.
    """
    metadata = metadata or {}
    title_prefix = (metadata.get("title") or "").strip()
    document_title = (
        f"{title_prefix} - {document_name}"
        if title_prefix
        else document_name
    )

    return {
        "title": document_title,
        "author": metadata.get("author") or "",
        "subject": metadata.get("subject") or "",
        "keywords": metadata.get("keywords") or "",
    }


@dataclass(frozen=True)
class OcrOptions:
    """How to OCR a document.

    These eight settings travelled as eight separate parameters on every call,
    which made ocr_document_to_pdf a thirteen-argument function and meant every
    caller had to remember the full set. They vary together and belong together.
    """

    language: str = "eng"
    skip_existing: bool = True
    save_pdfa: bool = True
    skip_messy: bool = True
    metadata: Optional[dict] = None
    tesseract_path: Optional[str | Path] = None
    reduce_size_enabled: bool = True
    compression_profile_key: str = DEFAULT_PROFILE_KEY


def ocr_document_to_pdf(
    input_files: list[Path],
    output_pdf_path: str | Path,
    document_name: str,
    options: Optional[OcrOptions] = None,
    progress_callback: Optional[Callable[[dict], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> Outcome:
    """
    OCR one ordered document file set into one searchable PDF.

    A success carries the written path. `details` carries the readiness
    assessment -- the page count, the average score, and which pages the quality
    gate flagged -- together with whether PDF/A was actually used, which the
    caller needs because PDF/A can be asked for and quietly not achieved.
    """
    options = options or OcrOptions()
    language = options.language
    skip_existing = options.skip_existing
    save_pdfa = options.save_pdfa
    skip_messy = options.skip_messy
    metadata = options.metadata
    tesseract_path = options.tesseract_path
    reduce_size_enabled = options.reduce_size_enabled
    compression_profile_key = options.compression_profile_key

    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if not input_files:
        return Outcome.fail("No input files provided.")

    try:
        input_pages = _build_input_page_manifest(input_files)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        return Outcome.fail(f"Invalid input document: {exc}")
    if not input_pages:
        return Outcome.fail("No input pages found.")

    if should_cancel and should_cancel():
        return Outcome.abort()

    if skip_existing and output_pdf_path.exists():
        return Outcome.skip(
            "Output PDF already exists",
            page_count=len(input_pages),
            average_score=0.0,
            flagged_pages=[],
            should_skip=False,
        )

    readiness = assess_document_ocr_readiness(
        input_files,
        progress_callback=progress_callback,
        should_cancel=should_cancel,
    )
    if readiness.get("cancelled"):
        return Outcome.abort(**readiness)

    flagged_page_indexes = set()
    if skip_messy:
        for item in readiness.get("flagged_pages", []):
            try:
                page_index = int(item.get("page_index"))
            except (TypeError, ValueError):
                continue
            if page_index >= 0:
                flagged_page_indexes.add(page_index)
    readiness_warnings = []
    if flagged_page_indexes:
        readiness_warnings.append(
            f"Quality precheck flagged {len(flagged_page_indexes)} page(s). "
            "Flagged pages were included without OCR text."
        )
    readiness["warnings"] = readiness_warnings

    document_metadata = _build_document_metadata(
        document_name=document_name,
        metadata=metadata,
    )

    requested_pdfa = bool(save_pdfa and detect_ocrmypdf_module())
    ocr_page_numbers = [
        page_no
        for page_no in range(1, len(input_pages) + 1)
        if (page_no - 1) not in flagged_page_indexes
    ]
    used_pdfa = requested_pdfa
    if requested_pdfa and flagged_page_indexes and not ocr_page_numbers:
        used_pdfa = False
        readiness_warnings.append(
            "All pages were flagged by the quality precheck, so output was created "
            "without OCR text."
        )
    elif requested_pdfa and flagged_page_indexes and not _ocrmypdf_supports_pages_option():
        used_pdfa = False
        readiness_warnings.append(
            "OCRmyPDF on this machine cannot limit OCR to selected pages, so mixed-page "
            "output was created as standard searchable PDF (not PDF/A)."
        )

    if used_pdfa:
        if should_cancel and should_cancel():
            return Outcome.abort(**readiness, used_pdfa=used_pdfa)
        with tempfile.TemporaryDirectory(prefix="dpa-ocr-") as temp_dir:
            temp_input_pdf = Path(temp_dir) / "input_document.pdf"
            success, error = build_input_pdf_from_images(input_files, temp_input_pdf)
            if not success:
                return Outcome.fail(error, **readiness, used_pdfa=used_pdfa)

            written = _run_ocrmypdf(
                input_pdf_path=temp_input_pdf,
                output_pdf_path=output_pdf_path,
                language=language,
                metadata=document_metadata,
                save_pdfa=True,
                ocr_page_numbers=ocr_page_numbers if flagged_page_indexes else None,
            )
    else:
        written = _run_tesseract_document_workflow(
            input_files=input_files,
            output_pdf_path=output_pdf_path,
            language=language,
            metadata=document_metadata,
            tesseract_path=tesseract_path,
            progress_callback=progress_callback,
            should_cancel=should_cancel,
            reduce_size_enabled=reduce_size_enabled,
            compression_profile_key=compression_profile_key,
            skip_ocr_page_indexes=flagged_page_indexes if skip_messy else None,
        )

    details = {**readiness, "used_pdfa": used_pdfa}
    if written.was_cancelled:
        return Outcome.abort(**details)
    if not written.succeeded:
        return Outcome.fail(written.error or "OCR failed", **details)
    return Outcome.ok(output_pdf_path, **details)


