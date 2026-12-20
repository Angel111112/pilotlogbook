"""One-pass offline clock/duration arithmetic experiment, not a correctness claim."""
import argparse
import hashlib
import io
import json
import math
import re
import sys
import tempfile
from pathlib import Path

from pilotlog.transfer import comparison_parts

BOXES_PATH = Path(__file__).with_name("boxes.json")
FIELDS = ("departure", "arrival", "duration")
MANUAL_NOTE = (
    "Справочно: при отдельной визуальной проверке внизу страницы прочитано: "
    "6 вылетов и 8:05. "
    "Это не OCR; запись не используется для исправления или проверки распознавания."
)


def parse_clock(raw):
    """Four literal ASCII digits, HHMM, without repairs or day inference."""
    if not isinstance(raw, str) or re.fullmatch(r"[0-9]{4}", raw) is None:
        return None
    hours, minutes = int(raw[:2]), int(raw[2:])
    return hours * 60 + minutes if hours < 24 and minutes < 60 else None


def parse_duration(raw):
    """Positive minutes below one day; allow only the existing terminal mark."""
    if not isinstance(raw, str):
        return None
    digits = comparison_parts("rees", [raw])[0]
    if re.fullmatch(r"[0-9]+", digits) is None:
        return None
    value = int(digits)
    return value if 1 <= value <= 1439 else None


def _preflight(base):
    from PIL import Image

    boxes_bytes = BOXES_PATH.read_bytes()
    spec = json.loads(boxes_bytes)["rees"]
    if (spec["file"] != "rees.jpg" or spec["columns"] != ["elapsed_minutes"]
            or set(spec["boxes"]) != {f"{n:02d}" for n in range(1, 7)}):
        raise ValueError("Expected rees.jpg with exactly six duration boxes")
    payload = (base / "samples" / "rees.jpg").read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if digest != spec["sha256"]:
        raise ValueError("SHA256 mismatch: rees.jpg")
    all_boxes = []
    with Image.open(io.BytesIO(payload)) as original:
        for n in range(1, 7):
            key = f"{n:02d}"
            boxes = spec["boxes"][key]
            if not isinstance(boxes, list) or len(boxes) != 1:
                raise ValueError("Expected one duration box per row")
            box = boxes[0]
            if (not isinstance(box, list) or len(box) != 4
                    or any(type(value) is not int for value in box)):
                raise ValueError("Box must contain four integer boundaries")
            _, top, _, bottom = box
            row_boxes = [[95, top, 157, bottom], [157, top, 211, bottom], box]
            for x0, y0, x1, y1 in row_boxes:
                if not (0 <= x0 < x1 <= original.width and 0 <= y0 < y1 <= original.height):
                    raise ValueError("Box outside image bounds")
            all_boxes.append((key, row_boxes))
        image = original.convert("RGB")
    return image, all_boxes, digest, hashlib.sha256(boxes_bytes).hexdigest()


def _read(reader, crop, field):
    result = {"raw": None, "confidence": None, "minutes": None, "error": None}
    try:
        raw, confidence = reader(crop)  # One attempt only; no transformations or retries.
        if not isinstance(raw, str):
            raise TypeError("OCR text must be a string")
        result["raw"] = raw
        confidence = float(confidence)
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("OCR confidence must be finite in [0, 1]")
        result["confidence"] = confidence
        result["minutes"] = parse_duration(raw) if field == "duration" else parse_clock(raw)
    except (OSError, ValueError, TypeError, RuntimeError) as error:
        result["error"] = f"{type(error).__name__}: {error}"
    return result


def _check(cells):
    start, end, duration = (cells[field]["minutes"] for field in FIELDS)
    clock_delta = end - start if start is not None and end is not None else None
    result = {"clock_delta_minutes": clock_delta, "difference_minutes": None,
              "status": "недостаточно данных", "reason": ""}
    if start is None or end is None or duration is None:
        result["reason"] = "Есть отсутствующее, ошибочное или недопустимое чтение"
    elif clock_delta < 0:
        result["reason"] = "Посадка раньше вылета; переход суток не предполагается"
    else:
        difference = clock_delta - duration
        result.update(difference_minutes=difference,
                      status="арифметика совпала" if difference == 0 else "есть расхождение",
                      reason="Только арифметика чтений; не подтверждение верности OCR")
    return result


def _excel(report, folder):
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as ExcelImage
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "Проверка часов"

    def put(row, column, value):
        cell = sheet.cell(row, column, value)
        if isinstance(value, str):
            cell.data_type = "s"  # Including leading '=': never a formula.
            cell.number_format = "@"
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        return cell

    for n, text in enumerate([
        "ЭКСПЕРИМЕНТ — арифметика OCR, не подтверждение верности. Сверяйте с фрагментами.",
        "По одному чтению каждого оригинального фрагмента. Без исправлений и перехода суток. Порядок строк фиксирован; сортировка отключена.",
        MANUAL_NOTE,
    ], 1):
        put(n, 1, text)
        sheet.merge_cells(start_row=n, start_column=1, end_row=n, end_column=14)
        sheet.row_dimensions[n].height = 30
    headers = ["Строка", "Вылет: оригинал", "Вылет: OCR", "Вылет: ЧЧ:ММ",
               "Посадка: оригинал", "Посадка: OCR", "Посадка: ЧЧ:ММ",
               "Длительность: оригинал", "Длительность: OCR", "Длительность, мин",
               "Посадка − вылет, мин", "Разность − длительность, мин", "Результат", "Пояснение"]
    for column, header in enumerate(headers, 1):
        cell = put(4, column, header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="284B63")
    sheet.row_dimensions[4].height = 43
    for index, row in enumerate(report["rows"], 5):
        put(index, 1, row["id"])
        sheet.row_dimensions[index].height = 49
        for field, column in zip(FIELDS, (2, 5, 8)):
            reading = row["cells"][field]
            drawing = ExcelImage(str(folder / reading["image"]))
            sheet.add_image(drawing, reading["excel_anchor"])
            put(index, column + 1, reading["raw"])
            minutes = reading["minutes"]
            display = (None if minutes is None else
                       (minutes if field == "duration" else f"{minutes // 60:02d}:{minutes % 60:02d}"))
            put(index, column + 2, display)
        check = row["check"]
        put(index, 11, check["clock_delta_minutes"])
        put(index, 12, check["difference_minutes"])
        status = put(index, 13, check["status"])
        status.fill = PatternFill("solid", fgColor=(
            "E2EFDA" if check["status"] == "арифметика совпала" else "FFF0C2"))
        put(index, 14, check["reason"] + "; ".join(
            f"{field}: {row['cells'][field]['error']}" for field in FIELDS
            if row["cells"][field]["error"]))
    summary = report["summary"]
    put(12, 1, f"Итог длительностей OCR: {summary['status']}; валидны {summary['valid_duration_count']}/6")
    sheet.merge_cells("A12:I12")
    put(12, 10, summary["sum_minutes"])
    put(13, 1, "Итог — только по шести допустимым длительностям, не оценка точности. Пропуски не нули. Разность в L = K − J.")
    sheet.merge_cells("A13:N13")
    sheet.row_dimensions[12].height = 30
    sheet.row_dimensions[13].height = 30
    widths = [8, 12, 12, 11, 12, 12, 11, 12, 13, 13, 14, 14, 23, 38]
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = "B5"
    sheet.sheet_view.showGridLines = False
    sheet.protection.sheet = True
    sheet.protection.sort = True  # Locked sheet: don't detach pictures by reordering rows.
    sheet.protection.autoFilter = True
    sheet.protection.objects = True
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 1
    sheet.print_options.horizontalCentered = True
    sheet.print_area = "A1:N13"
    try:
        with (folder / "clock_check.xlsx").open("xb") as stream:
            book.save(stream)
    finally:
        book.close()


def run():
    from pilotlog import __main__ as cli
    from pilotlog import public

    cli._block_network()  # Must precede even importing/constructing the OCR engine.
    from pilotlog import vision

    base = public.local_base()
    image, boxes, digest, boxes_digest = _preflight(base)
    try:
        reader = vision.make_reader()
        jobs = base / "jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        if jobs.resolve().parent != base.resolve():
            raise ValueError("Jobs directory must remain local")
        folder = Path(tempfile.mkdtemp(prefix="clock-check-", dir=jobs))
        (folder / "crops").mkdir()
        report = {
            "source": {"file": "rees.jpg", "sha256": digest, "size": list(image.size)},
            "boxes_sha256": boxes_digest,
            "protocol": {"network_blocked": True, "reader_instances": 1,
                         "recognition_calls": 0, "reference_loaded": False,
                         "processing": "none; original crops, one attempt per fragment",
                         "day_rollover_assumed": False,
                         "difference_definition": "arrival - departure - duration (minutes)"},
            "manual_note": {"is_ocr": False, "text": MANUAL_NOTE},
            "rows": [],
        }
        for index, (key, row_boxes) in enumerate(boxes, 5):
            cells = {}
            for field, box, column in zip(FIELDS, row_boxes, ("B", "E", "H")):
                relative = f"crops/{key}-{field}.png"
                with image.crop(tuple(box)) as crop:
                    crop.save(folder / relative, format="PNG")
                    report["protocol"]["recognition_calls"] += 1
                    reading = _read(reader, crop, field)
                reading.update(bbox=box, image=relative, excel_anchor=f"{column}{index}")
                cells[field] = reading
            report["rows"].append({"id": key, "cells": cells, "check": _check(cells)})
    finally:
        image.close()
    durations = [row["cells"]["duration"]["minutes"] for row in report["rows"]]
    valid = sum(value is not None for value in durations)
    report["summary"] = {"status": "полный" if valid == 6 else "неполный",
                         "valid_duration_count": valid, "expected_count": 6,
                         "sum_minutes": sum(durations) if valid == 6 else None}
    with (folder / "clock_check.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    _excel(report, folder)
    return folder


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.parse_args(argv)
    try:
        print(run())
        return 0
    except (OSError, ValueError, TypeError, RuntimeError, KeyError) as error:
        print(f"clock_check: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
