import json
import sys
import types

import pytest

from pilotlog import __main__ as cli


@pytest.fixture
def dependencies(monkeypatch, tmp_path):
    from PIL import Image

    calls = []
    vision = types.ModuleType("pilotlog.vision")
    vision.iter_images = lambda path, page_numbers=None: iter(
        [(1, Image.new("RGB", (120, 80), "white"))]
    )
    vision.detect_grid = lambda image: ([10, 110], [10, 70])
    vision.make_reader = lambda: calls.append("reader") or object()
    vision.extract = lambda image, layout, reader: {
        "size": list(image.size),
        "cells": [{
            "row": 1, "field": "total", "kind": "flight",
            "bbox": [10, 10, 110, 70], "raw": "1.0", "confidence": 0.9,
        }],
    }
    core = types.ModuleType("pilotlog.core")

    def analyze(page, date_format, time_format):
        calls.append((date_format, time_format))
        for cell in page["cells"]:
            cell.update(value=3600, flags=["check"])
        page.update(flags=[], reconciliation={
            "status": "not_available", "sum_seconds": 3600,
            "printed_seconds": None, "delta_seconds": None,
        })
        return page

    core.analyze = analyze
    sheet = types.ModuleType("pilotlog.sheet")
    sheet.write_draft = lambda pages, path: path.write_bytes(b"mock workbook")
    for name, module in (("vision", vision), ("core", core), ("sheet", sheet)):
        monkeypatch.setitem(sys.modules, f"pilotlog.{name}", module)
    monkeypatch.setattr(cli, "_block_network", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    return calls, vision


@pytest.fixture
def inputs(tmp_path):
    source = tmp_path / "scan.png"
    source.write_bytes(b"mock image")
    layout = tmp_path / "layout.json"
    layout.write_text(json.dumps({
        "grid": "auto", "fields": ["total"], "header_rows": 1,
        "total_rows": 1, "date_format": "dmy", "time_format": "decimal",
    }), encoding="utf-8")
    return source, layout


def test_ingest(dependencies, inputs, tmp_path):
    source, layout = inputs
    out = tmp_path / "job"
    assert cli.main(["ingest", str(source), "--layout", str(layout),
                     "--out", str(out)]) == 0
    data = json.loads((out / "draft.json").read_text(encoding="utf-8"))
    assert data["status"] == "DRAFT"
    assert data["pages"][0]["cells"][0]["value"] == 3600
    assert (out / "draft.xlsx").exists()
    assert (out / "review.png").exists()
    assert dependencies[0] == ["reader", ("dmy", "decimal")]


def test_preview_never_constructs_reader(dependencies, inputs, tmp_path):
    assert cli.main(["preview", str(inputs[0])]) == 0
    assert dependencies[0] == []
    jobs = list((tmp_path / "local" / "PilotLogbook" / "jobs").iterdir())
    assert (jobs[0] / "preview-001.png").exists()
    assert json.loads((jobs[0] / "preview.json").read_text())["pages"][0]["size"] == [120, 80]


def test_existing_output_is_preserved(dependencies, inputs, tmp_path):
    out = tmp_path / "existing"
    out.mkdir()
    marker = out / "keep"
    marker.write_text("unchanged")
    assert cli.main(["ingest", str(inputs[0]), "--layout", str(inputs[1]),
                     "--out", str(out)]) == 2
    assert marker.read_text() == "unchanged"
    assert dependencies[0] == []


@pytest.mark.parametrize("change", [
    {"header_rows": True}, {"total_rows": -1}, {"date_format": "auto"},
    {"time_format": "minutes"}, {"grid": {"x": [2, 1], "y": [0, 10]}},
    {"fields": ["total", "total"]},
])
def test_bad_layout(dependencies, inputs, tmp_path, change):
    source, layout = inputs
    data = json.loads(layout.read_text())
    data.update(change)
    layout.write_text(json.dumps(data))
    assert cli.main(["ingest", str(source), "--layout", str(layout),
                     "--out", str(tmp_path / "job")]) == 2
    assert dependencies[0] == []


def test_duplicates_preserved(dependencies, inputs, tmp_path):
    _calls, vision = dependencies
    original = vision.iter_images
    vision.iter_images = lambda path, page_numbers=None: iter(
        list(original(path)) * 2
    )
    out = tmp_path / "job"
    assert cli.main(["ingest", str(inputs[0]), "--layout", str(inputs[1]),
                     "--out", str(out)]) == 0
    pages = json.loads((out / "draft.json").read_text())["pages"]
    assert len(pages) == 2
    assert all("duplicate" in page["cells"][0]["flags"] for page in pages)


def test_page_limit(dependencies, inputs, tmp_path):
    _, vision = dependencies
    from PIL import Image
    vision.iter_images = lambda path, page_numbers=None: (
        (n, Image.new("RGB", (10, 10))) for n in range(1, 102)
    )
    assert cli.main(["preview", str(inputs[0])]) == 2


def test_onedrive_rejected(tmp_path):
    with pytest.raises(ValueError):
        cli._local(tmp_path / "OneDrive - Company" / "scan.png")


def test_network_guard(monkeypatch):
    import socket
    monkeypatch.setattr(socket.socket, "connect", socket.socket.connect)
    monkeypatch.setattr(socket.socket, "connect_ex", socket.socket.connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", socket.socket.sendto)
    monkeypatch.setattr(socket, "create_connection", socket.create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", socket.getaddrinfo)
    cli._block_network()
    with pytest.raises(OSError):
        socket.create_connection(("example.invalid", 443))
