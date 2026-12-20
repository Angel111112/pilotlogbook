from datetime import datetime

import pytest
from openpyxl import load_workbook

from pilotlog.sheet import write_draft


def cell(row, field, raw, value=None, flags=None, kind="flight"):
    return {
        "row": row, "field": field, "kind": kind,
        "bbox": [1, 2, 30, 40], "raw": raw, "confidence": 0.9,
        "value": value, "flags": flags or [],
    }


def test_workbook(tmp_path):
    path = tmp_path / "draft.xlsx"
    pages = [{
        "page": 3, "size": [100, 200], "flags": ["check_page"],
        "cells": [
            cell(1, "date", "2026-01-02", "2026-01-02"),
            cell(1, "tail", "00123", "00123"),
            cell(1, "from", "=HYPERLINK(\"bad\")", "=HYPERLINK(\"bad\")"),
            cell(1, "total", "25:00:01", 90001, ["uncertain"]),
            cell(1, "notes", "a\x00b", "ab"),
            cell(2, "tail", "00001", "00001"),
            cell(3, "total", "25:00:02", 90002, kind="page_total"),
        ],
        "reconciliation": {
            "status": "mismatch", "sum_seconds": 90001,
            "printed_seconds": 90002, "delta_seconds": 1,
        },
    }]
    write_draft(pages, path)
    book = load_workbook(path)
    assert book.sheetnames == [
        "Flights", "Aircraft", "Review", "Reconciliation", "Unmapped"
    ]
    flights = book["Flights"]
    assert flights.max_row == 4
    assert flights["C3"].value == datetime(2026, 1, 2)
    assert flights["D3"].value == "00123"
    assert flights["E3"].data_type == "s"
    assert flights["E3"].value.startswith("=")
    assert flights["G3"].value.total_seconds() == 90001
    assert flights["G3"].number_format == "[h]:mm:ss"
    assert flights["G3"].fill.fgColor.rgb == "00FFF0C2"
    assert flights["D4"].value == "00001"
    assert flights.freeze_panes == "C3"
    assert flights.auto_filter.ref == "A2:K4"
    review = book["Review"]
    assert review.max_row == 9
    assert review["H7"].value == "ab"
    assert review["M6"].value == "uncertain"
    assert book["Unmapped"]["E3"].value == "notes"
    reconciliation = book["Reconciliation"]
    assert reconciliation["D3"].value.total_seconds() == 90001
    assert reconciliation["E3"].value.total_seconds() == 90002
    assert reconciliation["F3"].value == 1
    assert reconciliation["F3"].number_format == '+0;-0;0'
    assert "check_page" in reconciliation["G3"].value
    assert all(sheet["A1"].value.startswith("DRAFT") for sheet in book)
    assert all(
        c.data_type != "f"
        for sheet in book for row in sheet for c in row
    )
    book.close()


def test_exclusive_creation_and_duplicate_conflict(tmp_path):
    path = tmp_path / "draft.xlsx"
    pages = [{"cells": [
        cell(1, "tail", "001", "001"),
        cell(1, "tail", "002", "002"),
    ]}]
    write_draft(pages, path)
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_draft([], path)
    assert path.read_bytes() == original
    book = load_workbook(path)
    assert book["Flights"]["D3"].value == "001"
    assert "conflict:tail" in book["Flights"]["K3"].value
    assert "conflict:tail" in book["Review"]["M3"].value
    assert "conflict:tail" in book["Review"]["M4"].value
    book.close()


def test_review_image_trace(tmp_path):
    path = tmp_path / "draft.xlsx"
    missing = cell(1, "total", "26", None, ["missing_decimal_separator"])
    missing["review_filename"] = "review-012.png"
    write_draft([{"cells": [missing]}], path)
    book = load_workbook(path)
    try:
        assert book["Review"]["N3"].value == "review-012.png"
        assert book["Review"]["H3"].value == "26"
        assert book["Flights"]["G3"].value is None
    finally:
        book.close()


def test_empty_workbook(tmp_path):
    path = tmp_path / "empty.xlsx"
    write_draft([], path)
    book = load_workbook(path)
    assert len(book.sheetnames) == 5
    assert book["Flights"].max_row == 2
    book.close()
