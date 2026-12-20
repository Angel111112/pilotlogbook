"""Create review-only Excel drafts from enriched OCR pages."""

import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

_FIELDS = ("date", "tail", "from", "to", "total", "pic", "night", "landings")
_DURATIONS = {"total", "pic", "night"}
_BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_WARNING = PatternFill("solid", fgColor="FFF0C2")


def _text(value):
    return _BAD_XML.sub("", str(value))[:32767]


def _put(ws, row, column, value):
    target = ws.cell(row, column)
    if isinstance(value, str):
        target.value = _text(value)
        target.data_type = "s"
    else:
        target.value = value
    return target


def _flags(value):
    return [str(item) for item in (value or [])]


def _joined(flags):
    return "; ".join(dict.fromkeys(flags))


def _value(cell):
    value = cell.get("value")
    field = cell.get("field")
    if value is None:
        return None
    if field in _DURATIONS:
        if type(value) is not int or value < 0:
            raise ValueError("invalid duration")
        return timedelta(seconds=value)
    if field == "landings":
        if type(value) is not int or value < 0:
            raise ValueError("invalid landings")
        return value
    if field == "date":
        return date.fromisoformat(value)
    return str(value)


def _sheet(book, name, headers):
    ws = book.create_sheet(name)
    ws.append(["DRAFT / review required — verify against source pages"])
    ws.merge_cells(start_row=1, start_column=1, end_row=1,
                   end_column=len(headers))
    ws["A1"].font = Font(bold=True, color="8B432A", size=14)
    ws["A1"].fill = PatternFill("solid", fgColor="FFF0C2")
    ws.row_dimensions[1].height = 30
    ws.append(headers)
    for cell in ws[2]:
        cell.font = Font(bold=True, color="284B63")
        cell.fill = PatternFill("solid", fgColor="DCEAF3")
    ws.freeze_panes = "C3"
    return ws


def _append(ws, values, warning=False):
    row = ws.max_row + 1
    for column, value in enumerate(values, 1):
        cell = _put(ws, row, column, value)
        if warning:
            cell.fill = _WARNING
    return row


def write_draft(pages: list[dict], path: Path) -> None:
    book = Workbook()
    book.remove(book.active)
    flights = _sheet(book, "Flights", [
        "Page", "Data row", "Date", "Aircraft", "From", "To",
        "Total", "PIC", "Night", "Landings", "Flags",
    ])
    aircraft = _sheet(book, "Aircraft", ["Aircraft", "Flight rows", "Flags"])
    review_headers = [
        "Page", "Data row", "Kind", "Field", "X0", "Y0", "X1",
        "Raw text", "Y1", "Confidence", "Value", "Page flags", "Flags",
        "Review filename",
    ]
    review = _sheet(book, "Review", review_headers)
    reconciliation = _sheet(book, "Reconciliation", [
        "Page", "Status", "Review required", "Flight sum", "Printed total",
        "Delta seconds (printed minus sum)", "Flags",
    ])
    unmapped = _sheet(book, "Unmapped", [
        "Page", "Data row", "Kind", "Raw text", "Field",
        "Value", "Flags", "Coordinates",
    ])
    tails: defaultdict[str, int] = defaultdict(int)

    for index, page in enumerate(pages, 1):
        number = page.get("page", index)
        page_flags = _flags(page.get("flags"))
        groups = defaultdict(list)
        for cell in page.get("cells", []):
            if cell.get("kind") == "flight":
                groups[cell["row"]].append(cell)
        conflicts = {}
        for row, cells in groups.items():
            counts: defaultdict[str | None, int] = defaultdict(int)
            for cell in cells:
                counts[cell.get("field")] += 1
            conflicts[row] = [
                f"conflict:{field}" for field, count in counts.items()
                if count > 1
            ]

        for cell in page.get("cells", []):
            flags = _flags(cell.get("flags"))
            if cell.get("kind") == "flight":
                flags += conflicts[cell["row"]]
            try:
                value = _value(cell)
            except (TypeError, ValueError, OverflowError):
                value = None
                flags.append("invalid_value")
            if value is None and cell.get("raw"):
                flags.append("unparsed")
            bbox = list(cell.get("bbox", []))
            bbox = (bbox + [None] * 4)[:4]
            r = _append(review, [
                number, cell.get("row"), cell.get("kind"), cell.get("field"),
                bbox[0], bbox[1], bbox[2], str(cell.get("raw", "")),
                bbox[3], cell.get("confidence"), value,
                _joined(page_flags), _joined(flags),
                cell.get("review_filename"),
            ], bool(flags or page_flags or cell.get("kind") == "page_total"))
            if cell.get("field") in _DURATIONS:
                review.cell(r, 11).number_format = "[h]:mm:ss"
            elif cell.get("field") == "date":
                review.cell(r, 11).number_format = "yyyy-mm-dd"
            if cell.get("field") not in _FIELDS:
                _append(unmapped, [
                    number, cell.get("row"), cell.get("kind"),
                    str(cell.get("raw", "")), cell.get("field"), value,
                    _joined(page_flags + flags), str(bbox),
                ], True)

        for row in sorted(groups):
            selected: dict[str | None, dict] = {}
            flags = list(conflicts[row])
            questionable = set()
            for cell in groups[row]:
                field = cell.get("field")
                flags += _flags(cell.get("flags"))
                if cell.get("flags"):
                    questionable.add(field)
                selected.setdefault(field, cell)
            values: list[Any] = []
            for field in _FIELDS:
                cell = selected.get(field)
                if cell is None:
                    values.append(None)
                    flags.append(f"missing:{field}")
                    questionable.add(field)
                    continue
                try:
                    value = _value(cell)
                except (TypeError, ValueError, OverflowError):
                    value = None
                    flags.append(f"invalid:{field}")
                if value is None and not (
                    field in ("pic", "night") and cell.get("raw") == ""
                    and not cell.get("flags")
                ):
                    flags.append(f"empty:{field}")
                    questionable.add(field)
                values.append(value)
            r = _append(flights, [number, row, *values, _joined(flags)])
            for column, field in enumerate(_FIELDS, 3):
                target = flights.cell(r, column)
                if field in _DURATIONS:
                    target.number_format = "[h]:mm:ss"
                elif field == "date":
                    target.number_format = "yyyy-mm-dd"
                if (field in questionable
                        or f"conflict:{field}" in conflicts[row]):
                    target.fill = _WARNING
            if flags:
                flights.cell(r, 11).fill = _WARNING
            if values[1] is not None:
                tails[values[1]] += 1

        rec = page.get("reconciliation") or {}
        status = rec.get("status", "not_available")
        rec_flags = list(page_flags)
        amounts: list[timedelta | None] = []
        for key in ("sum_seconds", "printed_seconds"):
            seconds = rec.get(key)
            if type(seconds) is int and seconds >= 0:
                try:
                    amounts.append(timedelta(seconds=seconds))
                except OverflowError:
                    amounts.append(None)
                    rec_flags.append(f"invalid:{key}")
            else:
                amounts.append(None)
        delta = rec.get("delta_seconds")
        if type(delta) is not int:
            delta = None
        r = _append(reconciliation, [
            number, status, "YES", *amounts, delta, _joined(rec_flags),
        ], status != "match" or bool(rec_flags))
        for column in (4, 5):
            reconciliation.cell(r, column).number_format = "[h]:mm:ss"
        reconciliation.cell(r, 6).number_format = "+0;-0;0"

    for tail, count in sorted(tails.items()):
        _append(aircraft, [tail, count, "DRAFT / review required"])

    for ws in book:
        ws.auto_filter.ref = f"A2:{get_column_letter(ws.max_column)}{ws.max_row}"
        ws.sheet_view.showGridLines = False
        for column in range(1, ws.max_column + 1):
            letter = get_column_letter(column)
            width = max(
                [len(str(ws.cell(2, column).value or ""))]
                + [
                    len(str(ws.cell(row, column).value or ""))
                    for row in range(3, ws.max_row + 1)
                ]
            )
            ws.column_dimensions[letter].width = min(55, max(14, width + 2))
        for row in ws.iter_rows(min_row=3):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if cell.fill.patternType is None and cell.row % 2:
                    cell.fill = PatternFill("solid", fgColor="F2F7FA")
        ws.print_title_rows = "1:2"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1

    try:
        with Path(path).open("xb") as stream:
            book.save(stream)
    finally:
        book.close()
