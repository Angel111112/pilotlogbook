"""Isolated checks; synthetic OCR values are never live trial results."""
import hashlib
import importlib
import importlib.util
import inspect
import io
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook
from PIL import Image


def experiment():
    assert importlib.util.find_spec("experiments.transfer.clock_check") is not None, (
        "clock_check experiment is not implemented"
    )
    return importlib.import_module("experiments.transfer.clock_check")


@pytest.mark.parametrize("raw,expected", [
    ("0000", 0), ("2359", 1439), ("0905", 545),
    ("2400", None), ("1260", None), ("905", None), ("12:30", None),
    ("１２３０", None), (" 1230", None), ("1230\n", None),
    ("12O0", None), ("", None), ("-", None),
])
def test_clock_is_exact_four_ascii_digits(raw, expected):
    assert experiment().parse_clock(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("1", 1), ("1439", 1439), ("075′", 75), ("75'", 75), ("75’", 75),
    ("0", None), ("00", None), ("1440", None), ("-", None),
    ("", None), ("7 5", None), (" 75", None), ("75\n", None),
    ("75′′", None), ("７５", None), ("1.5", None), ("+75", None),
])
def test_minutes_are_positive_and_only_one_terminal_mark_is_allowed(raw, expected):
    assert experiment().parse_duration(raw) == expected


@pytest.fixture
def sandbox(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    samples = tmp_path / "PilotLogbook" / "samples"
    samples.mkdir(parents=True)
    image = Image.new("RGB", (300, 320))
    image.putdata([(x % 256, y % 256, (x + y) % 256)
                   for y in range(320) for x in range(300)])
    image.save(samples / "rees.jpg")
    image.close()
    payload = (samples / "rees.jpg").read_bytes()
    boxes = {f"{n:02d}": [[211, 40 * n, 250, 40 * n + 30]]
             for n in range(1, 7)}
    manifest = {"rees": {"file": "rees.jpg", "sha256": hashlib.sha256(payload).hexdigest(),
                         "columns": ["elapsed_minutes"], "boxes": boxes}}
    manifest_path = tmp_path / "boxes.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    module = experiment()
    monkeypatch.setattr(module, "BOXES_PATH", manifest_path, raising=False)
    return tmp_path, manifest, payload


def fake_reader(monkeypatch, payload, rows):
    from pilotlog import __main__ as cli
    from pilotlog import vision

    events, calls = [], []
    original_open = Path.open

    def checked_open(path, *args, **kwargs):
        assert path.name != "reference.json", "reference must never be read"
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", checked_open)
    monkeypatch.setattr(cli, "_block_network", lambda: events.append("blocked"))
    image = Image.open(io.BytesIO(payload)).convert("RGB")
    values = iter(value for row in rows for value in row)

    def make_reader():
        assert events == ["blocked"]
        events.append("reader")

        def reader(crop):
            index = len(calls)
            n, column = divmod(index, 3)
            left, right = [(95, 157), (157, 211), (211, 250)][column]
            expected = image.crop((left, 40 * (n + 1), right, 40 * (n + 1) + 30))
            assert crop.size == expected.size
            assert crop.tobytes() == expected.tobytes(), "crop must be unprocessed"
            calls.append(crop.size)
            raw = next(values)
            if isinstance(raw, Exception):
                raise raw
            return raw, 0.8

        return reader

    monkeypatch.setattr(vision, "make_reader", make_reader)
    return events, calls


def test_live_contract_json_excel_text_and_images(sandbox, monkeypatch):
    folder, manifest, payload = sandbox
    rows = [("0900", "1000", "60′"), ("1100", "1205", "60"),
            ("2350", "0010", "20"), ("=1+1", "1300", "-"),
            ("1400", "1410", "10"), ("1500", "1500", "1")]
    events, calls = fake_reader(monkeypatch, payload, rows)
    job = experiment().run()
    assert job.parent == folder / "PilotLogbook" / "jobs"
    report = json.loads((job / "clock_check.json").read_text(encoding="utf-8"))
    assert events == ["blocked", "reader"]
    assert len(calls) == report["protocol"]["recognition_calls"] == 18
    assert report["source"]["sha256"] == manifest["rees"]["sha256"]
    assert report["protocol"]["reference_loaded"] is False
    assert report["summary"] == {"status": "неполный", "valid_duration_count": 5,
                                   "expected_count": 6, "sum_minutes": None}
    result = report["rows"]
    assert [row["id"] for row in result] == [f"{n:02d}" for n in range(1, 7)]
    assert [row["check"]["status"] for row in result] == [
        "арифметика совпала", "есть расхождение", "недостаточно данных",
        "недостаточно данных", "арифметика совпала", "есть расхождение"]
    assert result[1]["check"]["difference_minutes"] == 5
    assert result[2]["check"]["clock_delta_minutes"] == -1420
    assert result[2]["check"]["difference_minutes"] is None
    assert result[3]["cells"]["departure"]["raw"] == "=1+1"
    assert report["manual_note"]["is_ocr"] is False
    assert "6 вылетов" in report["manual_note"]["text"]
    assert "8:05" in report["manual_note"]["text"]
    assert report["manual_note"]["text"] == experiment().MANUAL_NOTE
    book = load_workbook(job / "clock_check.xlsx", data_only=False)
    sheet = book["Проверка часов"]
    assert sheet["A3"].value == experiment().MANUAL_NOTE
    assert sheet["C8"].value == "=1+1"
    assert sheet["C8"].data_type == "s"
    assert sheet["C5"].value == "0900" and sheet["C5"].data_type == "s"
    assert sheet.auto_filter.ref is None and not sheet.tables
    assert sheet.protection.sheet and sheet.protection.sort
    assert len(sheet._images) == 18
    assert not any(cell.data_type == "f" for row in sheet for cell in row)
    for index, row in enumerate(result, 5):
        for field, column in [("departure", 1), ("arrival", 4), ("duration", 7)]:
            cell = row["cells"][field]
            image = sheet._images[(index - 5) * 3 + ["departure", "arrival", "duration"].index(field)]
            assert image.anchor._from.row == index - 1
            assert image.anchor._from.col == column
            with Image.open(job / cell["image"]) as saved, Image.open(io.BytesIO(payload)) as source:
                assert saved.tobytes() == source.crop(cell["bbox"]).tobytes()
    assert "неполный" in sheet["A12"].value
    assert sheet["J12"].value is None
    book.close()


def test_complete_durations_total_and_new_jobs(sandbox, monkeypatch):
    _, _, payload = sandbox
    for _ in range(2):
        fake_reader(monkeypatch, payload, [("0900", "1000", "60")] * 6)
        job = experiment().run()
        report = json.loads((job / "clock_check.json").read_text(encoding="utf-8"))
        assert report["summary"]["sum_minutes"] == 360
        assert report["summary"]["status"] == "полный"
        if _ == 0:
            first = job
        else:
            assert job != first and first.exists()


@pytest.mark.parametrize("problem", ["hash", "box", "row_count"])
def test_preflight_before_ocr(sandbox, monkeypatch, problem):
    _, manifest, _ = sandbox
    from pilotlog import __main__ as cli
    from pilotlog import vision
    monkeypatch.setattr(cli, "_block_network", lambda: None)
    monkeypatch.setattr(vision, "make_reader", lambda: pytest.fail("OCR before validation"))
    if problem == "hash":
        manifest["rees"]["sha256"] = "0" * 64
    elif problem == "box":
        manifest["rees"]["boxes"]["06"] = [[211, 1, 400, 20]]
    else:
        del manifest["rees"]["boxes"]["06"]
    experiment().BOXES_PATH.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        experiment().run()


def test_one_ocr_error_is_recorded_and_not_zero(sandbox, monkeypatch):
    _, _, payload = sandbox
    rows = [("0900", "1000", "60")] * 5 + [("0900", "1000", RuntimeError("OCR failed"))]
    _, calls = fake_reader(monkeypatch, payload, rows)
    job = experiment().run()
    report = json.loads((job / "clock_check.json").read_text(encoding="utf-8"))
    cell = report["rows"][5]["cells"]["duration"]
    assert len(calls) == 18
    assert cell["raw"] is None and cell["minutes"] is None
    assert "OCR failed" in cell["error"]
    assert report["summary"]["sum_minutes"] is None
    assert report["rows"][5]["check"]["status"] == "недостаточно данных"


def test_sandbox_uses_pytest_temporary_path():
    assert "tmp_path" in inspect.signature(sandbox).parameters


def test_visual_note_cannot_be_attributed_to_user():
    note = experiment().MANUAL_NOTE
    assert note.startswith(
        "Справочно: при отдельной визуальной проверке внизу страницы прочитано: "
        "6 вылетов и 8:05. Это не OCR"
    )
    assert "пользоват" not in note.casefold()
    assert "вручную" not in note.casefold()
    assert "человек" not in note.casefold()


def test_unexpected_reader_programming_error_is_not_swallowed():
    def reader(crop):
        raise AssertionError("programming error")

    with pytest.raises(AssertionError, match="programming error"):
        experiment()._read(reader, None, "duration")


def test_main_has_no_required_arguments(monkeypatch, capsys):
    module = experiment()
    monkeypatch.setattr(module, "run", lambda: Path("new-job"), raising=False)
    assert module.main([]) == 0
    assert capsys.readouterr().out.strip() == "new-job"
