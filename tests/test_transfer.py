"""Offline transfer protocol: synthetic readers, never substitute real trial data."""

import hashlib
import importlib
import importlib.util
import io
import json
from pathlib import Path

import pytest
from PIL import Image, ImageOps


def transfer():
    assert importlib.util.find_spec("pilotlog.transfer") is not None, (
        "The offline two-reading transfer experiment is not implemented"
    )
    return importlib.import_module("pilotlog.transfer")


def fixture_data(monkeypatch, *, bad_hash=False, bad_box=False):
    image = Image.new("RGB", (12, 10), (120, 140, 160))
    image.putpixel((2, 2), (20, 20, 20))
    image.putpixel((3, 3), (240, 240, 240))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    image.close()
    payload = buffer.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    manifest, reference = {}, {}
    for source, count, columns in (
        ("soviet", 9, ["hour", "minute"]),
        ("rees", 6, ["elapsed_minutes"]),
    ):
        manifest[source] = {
            "file": source + ".png", "sha256": digest,
            "columns": columns,
            "boxes": {f"{n:02d}": [[1, 1, 8, 8] for _ in columns]
                      for n in range(1, count + 1)},
        }
        reference[source] = {
            f"{n:02d}": (["-", "-"] if n in (3, 6) else ["0", "00"])
            if source == "soviet" else ["75"]
            for n in range(1, count + 1)
        }
    if bad_hash:
        manifest["rees"]["sha256"] = "0" * 64
    if bad_box:
        manifest["rees"]["boxes"]["06"][0][2] = 13
    files = {
        "boxes.json": json.dumps(manifest).encode(),
        "reference.json": json.dumps(reference).encode(),
        "soviet.png": payload, "rees.png": payload,
    }
    events = []

    def read_bytes(path):
        events.append(path.name)
        return files[path.name]

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    return manifest, reference, events


def test_two_reading_protocol_and_separate_denominators(monkeypatch):
    module = transfer()
    manifest, reference, events = fixture_data(monkeypatch)
    from pilotlog import __main__ as cli
    from pilotlog import vision

    monkeypatch.setattr(cli, "_block_network", lambda: events.append("blocked"))
    calls = []

    def make_reader():
        assert events[0] == "blocked"
        assert "rees.png" in events  # All sources validated before engine creation.
        events.append("reader")

        def reader(crop):
            assert "reference.json" not in events
            assert crop.mode == "RGB"
            calls.append(crop.copy())
            events.append("ocr")
            return ("75′" if len(calls) > 36 else "0"), 0.75

        return reader

    monkeypatch.setattr(vision, "make_reader", make_reader)
    report = module.run(Path("samples"), Path("boxes.json"), Path("reference.json"))
    assert events.count("reader") == 1
    assert events.count("ocr") == 48
    assert events.index("reference.json") > max(
        i for i, event in enumerate(events) if event == "ocr"
    )
    assert len(report["sources"]["soviet"]["rows"]) == 9
    assert len(report["sources"]["rees"]["rows"]) == 6
    for index in range(0, len(calls), 2):
        raw, processed = calls[index:index + 2]
        expected = ImageOps.expand(
            ImageOps.autocontrast(raw.convert("L")).resize(
                (21, 21), Image.Resampling.LANCZOS,
            ).convert("RGB"), border=16, fill="white",
        )
        assert raw.size == (7, 7)
        assert processed.size == (53, 53)
        assert processed.tobytes() == expected.tobytes()
        raw.close()
        processed.close()
        expected.close()
    soviet = report["sources"]["soviet"]
    rees = report["sources"]["rees"]
    assert soviet["durations"]["as_is"] == {
        "correct": 0, "total": 7, "accuracy": 0.0,
    }
    assert soviet["dashes"]["as_is"]["total"] == 2
    assert soviet["agreement"]["durations"]["matched"] == 7
    assert soviet["agreement"]["durations"]["wrong"] == 7
    assert rees["durations"]["processed"]["accuracy"] == 1.0
    assert rees["agreement"]["durations"]["correct"] == 6
    cell = rees["rows"]["01"]["as_is"][0]
    assert cell == {"raw": "75′", "confidence": 0.75}
    assert report["aggregate_agreement"]["durations"] == {
        "total": 13, "matched": 13, "correct": 6, "wrong": 7,
        "accuracy": 6 / 13,
    }
    assert report["sources"]["soviet"]["sha256"] == manifest["soviet"]["sha256"]
    assert report["sources"]["rees"]["rows"]["01"]["reference"] == reference["rees"]["01"]


@pytest.mark.parametrize("bad_hash,bad_box,message", [
    (True, False, "SHA256"), (False, True, "bound"),
])
def test_preflight_fails_before_reader_or_reference(monkeypatch, bad_hash, bad_box, message):
    module = transfer()
    _, _, events = fixture_data(monkeypatch, bad_hash=bad_hash, bad_box=bad_box)
    from pilotlog import __main__ as cli
    from pilotlog import vision

    monkeypatch.setattr(cli, "_block_network", lambda: None)
    monkeypatch.setattr(vision, "make_reader", lambda: pytest.fail("reader before preflight"))
    with pytest.raises(ValueError, match=message):
        module.run(Path("samples"), Path("boxes.json"), Path("reference.json"))
    assert "reference.json" not in events


@pytest.mark.parametrize("source,parts,expected", [
    ("soviet", ["1", "00"], ["1", "00"]),
    ("soviet", ["0", "0"], ["0", "0"]),
    ("soviet", ["-", "-"], ["-", "-"]),
    ("soviet", ["O", "30"], ["O", "30"]),
    ("rees", ["075′"], ["075"]),
    ("rees", ["75'"], ["75"]),
    ("rees", ["75’"], ["75"]),
    ("rees", ["7 5"], ["7 5"]),
    ("rees", ["75 min"], ["75 min"]),
    ("rees", ["75′extra"], ["75′extra"]),
    ("rees", [" 75"], [" 75"]),
])
def test_only_trailing_minute_mark_can_be_removed(source, parts, expected):
    assert transfer().comparison_parts(source, parts) == expected


def test_strict_digits_dashes_missing_and_wrong_agreement():
    module = transfer()

    def reading(*parts):
        return [{"raw": part, "confidence": 0.99} for part in parts]

    rows = {
        "01": {"as_is": reading("1", "0"), "processed": reading("1", "0")},
        "02": {"as_is": reading("", "30"), "processed": reading("", "30")},
        "03": {"as_is": reading("-", "-"), "processed": reading("0", "00")},
        "04": {"as_is": reading("0", "00"), "processed": reading("0", "00")},
        "05": {"as_is": reading("1", "00"), "processed": reading("1", "00")},
    }
    reference = {"01": ["1", "00"], "02": ["0", "30"], "03": ["-", "-"],
                 "04": ["0", "00"], "05": ["1", "00"]}
    summary = module.evaluate("soviet", rows, reference)
    assert summary["durations"]["as_is"] == {"correct": 2, "total": 4, "accuracy": 0.5}
    assert summary["agreement"]["durations"] == {
        "matched": 3, "correct": 2, "wrong": 1, "total": 4, "accuracy": 0.5,
    }
    assert summary["dashes"]["as_is"]["correct"] == 1
    assert summary["dashes"]["processed"]["correct"] == 0
    with pytest.raises(ValueError, match="reference"):
        module.evaluate("soviet", rows, {**reference, "06": ["0", "30"]})


def test_resolve_samples_for_current_user(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert transfer().sample_dir() == tmp_path / "PilotLogbook" / "samples"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "OneDrive"))
    with pytest.raises(ValueError):
        transfer().sample_dir()


def test_cli_never_overwrites(monkeypatch):
    module = transfer()
    monkeypatch.setattr(Path, "exists", lambda path: True)
    monkeypatch.setattr(module, "run", lambda *args: pytest.fail("existing output ran OCR"))
    assert module.main(["--out", "already.json"]) == 2
