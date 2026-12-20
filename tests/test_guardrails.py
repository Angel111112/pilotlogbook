import hashlib
import json
import shutil
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from PIL import Image

from pilotlog import __main__ as cli
from pilotlog import core, sheet, vision


def cell(field, raw, kind="flight", row=1):
    return {"field": field, "raw": raw, "kind": kind, "row": row,
                "confidence": 1.0, "bbox": [0, 0, 10, 10]}


def analyzed(*cells):
    return core.analyze({"cells": list(cells)}, "ymd", "decimal")


@pytest.mark.parametrize("raw", ["6", "06", "00", "10"])
@pytest.mark.parametrize("kind", ["flight", "page_total"])
def test_integer_decimal_is_ambiguous(raw, kind):
    result = analyzed(cell("total", raw, kind))
    assert result["cells"][0]["value"] is None
    assert "missing_decimal_separator" in result["cells"][0]["flags"]


@pytest.mark.parametrize("raw,seconds", [("0", 0), ("6.0", 21600), ("25.0", 90000)])
def test_decimal_values_are_preserved(raw, seconds):
    result = analyzed(cell("total", raw))
    assert result["cells"][0]["value"] == seconds
    assert ("suspicious_duration" in result["cells"][0]["flags"]) == (seconds > 86400)


@pytest.mark.parametrize("field", ["total", "pic", "night", "landings"])
def test_long_numeric_values(field):
    result = analyzed(cell(field, "1" * 13))
    assert result["cells"][0]["value"] is None
    assert "numeric_too_long" in result["cells"][0]["flags"]


def test_optional_blanks_and_required_page_flags():
    result = analyzed(cell("total", "1.0"), cell("pic", ""), cell("night", ""))
    assert "missing_date" in result["flags"]
    for entry in result["cells"][1:]:
        assert entry["value"] is None
        assert entry["flags"] == []


def test_layout_can_be_read_from_onedrive(tmp_path):
    folder = tmp_path / "OneDrive"
    folder.mkdir()
    path = folder / "preset.json"
    layout = {"grid": "auto", "fields": ["total"], "header_rows": 0,
                  "total_rows": 0, "date_format": "ymd", "time_format": "decimal",
                  "flight_rows": 2}
    path.write_text(json.dumps(layout), encoding="utf-8")
    assert cli._layout(path) == layout
    with pytest.raises(ValueError):
        cli._local(folder / "scan.png")
    with pytest.raises(ValueError):
        cli._output(folder / "output")
    layout["flight_rows"] = 0
    path.write_text(json.dumps(layout), encoding="utf-8")
    with pytest.raises(ValueError):
        cli._layout(path)


def test_fixture_exception_requires_complete_manifest_and_exact_bytes(tmp_path, monkeypatch):
    root = tmp_path / "OneDrive" / "repo"
    fixtures = root / "kit" / "fixtures"
    shutil.copytree(cli.ROOT / "kit" / "fixtures", fixtures)
    monkeypatch.setattr(cli, "ROOT", root)
    path = fixtures / "p01.png"
    assert cli._sources(path) == [path.resolve()]
    assert len(cli._sources(fixtures)) == 24
    original = path.read_bytes()
    path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        cli._sources(path)
    path.write_bytes(original)
    other = fixtures / "p25.png"
    other.write_bytes(original)
    with pytest.raises(ValueError):
        cli._sources(path)
    with pytest.raises(ValueError):
        cli._sources(other)
    other.unlink()
    foreign = root / "user"
    foreign.mkdir()
    (foreign / path.name).write_bytes(original)
    with pytest.raises(ValueError):
        cli._sources(foreign / path.name)


@pytest.mark.parametrize("mutation", ["missing", "swapped", "extra_text"])
def test_fixture_set_rejects_missing_swapped_extra(tmp_path, monkeypatch, mutation):
    root = tmp_path / "repo"
    fixtures = root / "kit" / "fixtures"
    shutil.copytree(cli.ROOT / "kit" / "fixtures", fixtures)
    monkeypatch.setattr(cli, "ROOT", root)
    first, second = fixtures / "p01.png", fixtures / "p02.png"
    if mutation == "missing":
        second.unlink()
    elif mutation == "swapped":
        a, b = first.read_bytes(), second.read_bytes()
        first.write_bytes(b)
        second.write_bytes(a)
    else:
        (fixtures / "extra.txt").write_text("extra", encoding="utf-8")
    with pytest.raises(ValueError):
        cli._sources(first)


def test_synthetic_validates_before_ocr(tmp_path, monkeypatch):
    from pilotlog import synthetic

    monkeypatch.setattr(synthetic, "__file__", str(tmp_path / "pilotlog" / "synthetic.py"))
    calls = []
    monkeypatch.setattr(vision, "make_reader", lambda: calls.append("reader"))
    with pytest.raises(ValueError, match="[Ff]ixture"):
        synthetic.main(["--out", str(tmp_path / "report.json")])
    assert calls == []


def test_preview_without_grid(tmp_path):
    def missing(image):
        raise ValueError("No usable ruled grid detected")

    with Image.new("RGB", (20, 30), "white") as image:
        result = cli._preview(image, SimpleNamespace(detect_grid=missing), tmp_path, 1)
    assert result["grid"] is None
    assert result["size"] == [20, 30]
    assert result["warning"]
    assert (tmp_path / "preview-001.png").is_file()


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("bands,expected", [(1, None), (2, 2), (602, None)])
def test_grid_guardrails(monkeypatch, automatic, bands, expected):
    xs, ys = [0, 10], list(range(bands + 1))
    monkeypatch.setattr(vision, "detect_grid", lambda image: (xs, ys))
    layout = {"fields": ["total"], "header_rows": 0, "total_rows": 1,
                  "grid": "auto" if automatic else {"x": xs, "y": ys}}
    if expected is not None:
        layout["flight_rows"] = expected
    with Image.new("RGB", (10, 610), "white") as image, pytest.raises(ValueError):
        vision.extract(image, layout, lambda crop: ("", 1.0))


def test_valid_grid_count():
    layout = {"fields": ["total"], "header_rows": 0, "total_rows": 1,
                  "flight_rows": 1, "grid": {"x": [0, 10], "y": [0, 10, 20]}}
    with Image.new("RGB", (10, 20), "white") as image:
        assert len(vision.extract(image, layout, lambda crop: ("", 1.0))["cells"]) == 2


def test_flights_fills_are_field_specific(tmp_path):
    result = analyzed(cell("date", "2026-01-01"), cell("tail", "N1"),
                      cell("from", "AAA"), cell("to", "BBB"),
                      cell("total", "06"), cell("pic", ""),
                      cell("night", ""), cell("landings", "1"))
    path = tmp_path / "draft.xlsx"
    sheet.write_draft([result], path)
    book = load_workbook(path)
    try:
        ws = book["Flights"]
        assert ws["G3"].fill.fgColor.rgb == "00FFF0C2"
        for address in ("C3", "D3", "H3", "I3"):
            assert ws[address].fill.fgColor.rgb != "00FFF0C2"
        assert book["Reconciliation"]["G3"].value
    finally:
        book.close()


def test_single_review_filename_and_changed_source(tmp_path):
    source = tmp_path / "source.png"
    source.write_bytes(b"original")
    page = {"page": 1, "flags": ["low_confidence"],
            "cells": [dict(cell("total", "1.0"), flags=["low_confidence"])]}

    def images(path, page_numbers=None):
        yield 1, Image.new("RGB", (10, 10), "white")

    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cli._reviews([page], [(source, 1, digest)],
                 SimpleNamespace(iter_images=images), tmp_path)
    assert page["cells"][0]["review_filename"] == "review.png"
    assert (tmp_path / "review.png").is_file()
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        cli._reviews([page], [(source, 1, digest)],
                     SimpleNamespace(iter_images=images), tmp_path)


def test_ingest_provenance_with_minimal_vision_mock(tmp_path, monkeypatch):
    source = tmp_path / "source.png"
    source.write_bytes(b"source")
    output = tmp_path / "output"
    layout = {"grid": "auto", "fields": ["total"], "header_rows": 0, "total_rows": 0,
                  "date_format": "ymd", "time_format": "decimal"}
    preset = tmp_path / "layout.json"
    preset.write_text(json.dumps(layout), encoding="utf-8")

    def images(path, page_numbers=None):
        yield 1, Image.new("RGB", (10, 10), "white")

    fake = SimpleNamespace(
        iter_images=images, make_reader=lambda: None,
        extract=lambda image, layout, reader: {"cells": [cell("total", "1.0")]},
    )
    modules = {"pilotlog.vision": fake, "pilotlog.core": core,
               "pilotlog.sheet": SimpleNamespace(write_draft=lambda pages, path: None)}
    monkeypatch.setattr(cli.importlib, "import_module", lambda name: modules[name])
    monkeypatch.setattr(cli, "_block_network", lambda: None)
    assert cli.main(["ingest", str(source), "--layout", str(preset),
                     "--out", str(output)]) == 0
    draft = json.loads((output / "draft.json").read_text(encoding="utf-8"))
    assert draft["layout"] == layout
    page = draft["pages"][0]
    assert page["input_filename"] == source.name
    assert page["source_page"] == 1
    assert page["sha256"] == hashlib.sha256(b"source").hexdigest()
    assert page["cells"][0]["review_filename"] == "review.png"
