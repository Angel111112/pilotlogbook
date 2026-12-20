"""Local image loading, ruled-grid extraction, and offline recognition."""

import itertools
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

_MAX_BYTES = 25 * 1024 * 1024
_MAX_PIXELS = 32_000_000
_MAX_PAGES = 100


def _dimensions(width, height):
    if width <= 0 or height <= 0 or width * height > _MAX_PIXELS:
        raise ValueError("Image exceeds the 32 MP limit or has invalid dimensions")


def _selection(page_numbers, count):
    if page_numbers is None:
        return list(range(1, count + 1))
    if not isinstance(page_numbers, list) or any(
        type(n) is not int or not 1 <= n <= count for n in page_numbers
    ):
        raise ValueError(f"page_numbers must contain page numbers from 1 to {count}")
    return list(dict.fromkeys(page_numbers))


def iter_images(path: Path, page_numbers: list[int] | None = None):
    """Yield detached RGB images; PDF pages render at scale 3."""
    path = Path(path)
    try:
        if path.stat().st_size > _MAX_BYTES:
            raise ValueError("Input exceeds the 25 MiB limit")
        with path.open("rb") as stream:
            signature = stream.read(1024)
    except OSError as exc:
        raise ValueError(f"Cannot read input: {path}") from exc

    if b"%PDF-" in signature:
        import pypdfium2 as pdfium

        try:
            doc = pdfium.PdfDocument(str(path))
        except Exception as exc:
            raise ValueError("Cannot open PDF") from exc
        try:
            count = len(doc)
            if not 1 <= count <= _MAX_PAGES:
                raise ValueError("PDF must contain between 1 and 100 pages")
            selected = _selection(page_numbers, count)
            # Preflight every page before rendering any page.
            for index in range(count):
                page = doc[index]
                try:
                    width, height = page.get_size()
                    if not math.isfinite(width) or not math.isfinite(height):
                        raise ValueError("Invalid PDF page dimensions")
                    _dimensions(math.ceil(width * 3), math.ceil(height * 3))
                finally:
                    page.close()
            for number in selected:
                page = doc[number - 1]
                bitmap = None
                try:
                    bitmap = page.render(scale=3)
                    image = bitmap.to_pil().convert("RGB").copy()
                finally:
                    if bitmap is not None:
                        bitmap.close()
                    page.close()
                yield number, image
        finally:
            doc.close()
        return

    try:
        with Image.open(path) as source:
            if source.format not in {"JPEG", "PNG"}:
                raise ValueError("Input must be an actual JPEG, PNG, or PDF")
            if getattr(source, "n_frames", 1) != 1:
                raise ValueError("Animated or multi-frame images are unsupported")
            _dimensions(*source.size)
            selected = _selection(page_numbers, 1)
            if not selected:
                return
            image = ImageOps.exif_transpose(source).convert("RGB").copy()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Cannot decode JPEG or PNG") from exc
    yield 1, image


def _line_positions(mask, axis):
    projection = np.count_nonzero(mask, axis=axis)
    peak = int(projection.max(initial=0))
    if peak == 0:
        return []
    indices = np.flatnonzero(projection >= max(5, peak * 0.55))
    groups = []
    for value in indices:
        value = int(value)
        if not groups or value - groups[-1][-1] > 3:
            groups.append([value])
        else:
            groups[-1].append(value)
    return [
        round(np.average(group, weights=projection[group]))
        for group in groups
    ]


def detect_grid(image):
    """Find long horizontal and vertical rules without a fixed grid shape."""
    _dimensions(*image.size)
    gray = np.asarray(image.convert("L"))
    _, ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    height, width = gray.shape
    horizontal = cv2.morphologyEx(
        ink, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(8, width // 3), 1)),
    )
    vertical = cv2.morphologyEx(
        ink, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(8, height // 3))),
    )
    xs = _line_positions(vertical, axis=0)
    ys = _line_positions(horizontal, axis=1)
    if len(xs) < 2 or len(ys) < 2:
        raise ValueError("No usable ruled grid detected")
    return xs, ys


def _boundaries(values, limit):
    if (
        not isinstance(values, (list, tuple))
        or len(values) < 2
        or any(type(v) is not int or not 0 <= v <= limit for v in values)
        or any(b <= a for a, b in itertools.pairwise(values))
    ):
        raise ValueError("Grid boundaries must be increasing pixel integers within image")
    return list(values)


def _blank(crop):
    gray = np.asarray(crop.convert("L"), dtype=np.int16)
    background = int(np.percentile(gray, 90))
    return np.count_nonzero(gray < background - 12) < 2


def _recognize(reader, crop):
    if _blank(crop):
        return "", 1.0
    result = reader(crop)
    if not isinstance(result, tuple) or len(result) != 2:
        raise ValueError("reader must return (raw, confidence)")
    raw, confidence = result
    if not isinstance(raw, str):
        raise TypeError("reader raw text must be a string")
    try:
        confidence = float(confidence)
    except (TypeError, ValueError) as exc:
        raise ValueError("reader confidence must be a number in [0, 1]") from exc
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("reader confidence must be a number in [0, 1]")
    return raw, confidence


def extract(image, layout: dict, reader):
    """Return source cells; semantic values and reconciliation belong to core."""
    _dimensions(*image.size)
    fields = layout.get("fields")
    if (
        not isinstance(fields, list)
        or not fields
        or any(not isinstance(f, str) or not f for f in fields)
        or len(set(fields)) != len(fields)
    ):
        raise ValueError("fields must be a nonempty list of unique field names")
    headers = layout.get("header_rows", 1)
    totals = layout.get("total_rows", 1)
    if type(headers) is not int or headers < 0:
        raise ValueError("header_rows must be a nonnegative integer")
    if type(totals) is not int or totals not in (0, 1):
        raise ValueError("total_rows must be 0 or 1")
    if totals and "total" not in fields:
        raise ValueError("A total row requires a total field")
    grid = layout.get("grid", "auto")
    if grid == "auto":
        xs, ys = detect_grid(image)
    elif isinstance(grid, dict):
        xs = _boundaries(grid.get("x"), image.width)
        ys = _boundaries(grid.get("y"), image.height)
    else:
        raise ValueError("grid must be 'auto' or a dictionary of x/y boundaries")
    if len(xs) != len(fields) + 1:
        raise ValueError("Grid column count does not match fields")
    flight_rows = len(ys) - 1 - headers - totals
    expected = layout.get("flight_rows")
    if expected is not None and (type(expected) is not int or expected < 1):
        raise ValueError("flight_rows must be a positive integer")
    if flight_rows < 1:
        raise ValueError("Grid must include flight rows")
    if expected is not None and flight_rows != expected:
        raise ValueError("Grid flight row count does not match layout")
    if flight_rows * len(fields) + totals > 600:
        raise ValueError("Grid exceeds 600 cells per page")

    image = image.convert("RGB")
    cells = []
    for band in range(headers, len(ys) - 1):
        is_total = bool(totals and band == len(ys) - 2)
        for column, field in enumerate(fields):
            if is_total and field != "total":
                continue
            left, right = xs[column:column + 2]
            top, bottom = ys[band:band + 2]
            # Remove rule centers only; avoid proportional margins that lose dots.
            inset_x = min(2, (right - left - 1) // 2)
            inset_y = min(2, (bottom - top - 1) // 2)
            crop = image.crop((
                left + inset_x, top + inset_y,
                right - inset_x, bottom - inset_y,
            ))
            raw, confidence = _recognize(reader, crop)
            cells.append({
                "row": band - headers + 1,
                "field": field,
                "kind": "page_total" if is_total else "flight",
                "bbox": [left, top, right, bottom],
                "raw": raw,
                "confidence": confidence,
            })
    return {
        "size": list(image.size),
        "cells": cells,
        "flags": [],
        "reconciliation": {
            "status": "not_available",
            "sum_seconds": None,
            "printed_seconds": None,
            "delta_seconds": None,
        },
    }


def make_reader():
    """Create recognition-only RapidOCR using an installed bundled v6 model.

    Fail before constructing RapidOCR if its package has no bundled v6
    recognition model. Never fall back to automatic model downloads.
    """
    import rapidocr

    package = Path(rapidocr.__file__).resolve().parent
    models = sorted(
        p for p in package.rglob("*.onnx")
        if "rec" in p.name.lower() and "v6" in p.name.lower()
    )
    if not models:
        raise ValueError(
            "RapidOCR has no bundled PP-OCRv6 recognition ONNX model; "
            "install the model in the rapidocr package before using OCR"
        )
    engine = rapidocr.RapidOCR(params={
        "Global.use_det": False,
        "Global.use_cls": False,
        "Global.use_rec": True,
        "Rec.model_path": str(models[0]),
    })

    def reader(crop):
        crop = crop.convert("RGB")
        if _blank(crop):
            return "", 1.0
        result = engine(
            crop, use_det=False, use_cls=False, use_rec=True, text_score=0.0,
        )
        texts = getattr(result, "txts", None)
        scores = getattr(result, "scores", None)
        if texts is None or len(texts) == 0:
            return "", 0.0
        if scores is None or len(scores) != len(texts):
            raise ValueError("RapidOCR returned inconsistent recognition scores")
        weights = [max(1, len(text)) for text in texts]
        confidence = sum(float(s) * w for s, w in zip(scores, weights)) / sum(weights)
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("RapidOCR returned an invalid confidence")
        return " ".join(texts), confidence

    return reader
