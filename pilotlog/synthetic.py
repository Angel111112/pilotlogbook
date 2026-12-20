"""Local benchmark: python -m pilotlog.synthetic --out NEW_FILE.json."""
import argparse
import json
from pathlib import Path

FIELDS = ("date", "tail", "from", "to", "total", "pic", "night", "landings")
DURATIONS = {"total", "pic", "night"}


def _equal(field, expected, actual):
    if expected is None:
        return actual is None
    if field in DURATIONS:
        return type(expected) is int and type(actual) is int and actual == expected * 60
    return type(expected) is type(actual) and expected == actual


def evaluate(gold, predicted):
    """Compare minute-valued gold with second-valued predictions, without coercion.

    Cell and row denominators include extra rows. Nonempty accuracy covers
    expected cells only; zero counts as nonempty. Missing fields always fail.
    """
    ids = sorted(gold.keys() | predicted.keys())
    per_field = {field: {"correct": 0, "total": len(ids)} for field in FIELDS}
    errors, total_errors = {}, []
    correct_rows = nonempty_correct = nonempty_total = 0
    for flight_id in ids:
        expected, actual = gold.get(flight_id, {}), predicted.get(flight_id, {})
        wrong = []
        for field in FIELDS:
            correct = (
                flight_id in gold and flight_id in predicted
                and field in expected and field in actual
                and _equal(field, expected[field], actual[field])
            )
            per_field[field]["correct"] += int(correct)
            if field in expected and expected[field] is not None and expected[field] != "":
                nonempty_total += 1
                nonempty_correct += int(correct)
            if not correct:
                wrong.append(field)
        if wrong:
            errors[flight_id] = wrong
            if "total" in wrong:
                total_errors.append(flight_id)
        else:
            correct_rows += 1
    return {
        "rows": {"correct": correct_rows, "total": len(ids)},
        "nonempty": {"correct": nonempty_correct, "total": nonempty_total},
        "cells": {"correct": sum(v["correct"] for v in per_field.values()),
                  "total": len(ids) * len(FIELDS)},
        "per_field": per_field,
        "missing_rows": sorted(gold.keys() - predicted.keys()),
        "extra_rows": sorted(predicted.keys() - gold.keys()),
        "errors": errors,
        "total_duration_error_ids": total_errors,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("--out must name a new file")
    from .fixtures import validate
    validate(Path(__file__).absolute().parents[1])
    from .__main__ import _block_network
    _block_network()
    from . import vision
    from .core import analyze

    root = Path(__file__).resolve().parents[1]
    reader = vision.make_reader()
    predicted, pages = {}, {}
    for number in range(1, 25):
        page_id = f"p{number:02d}"
        layout_number = (number - 1) // 8 + 1
        layout = json.loads(
            (root / "layouts" / f"example-{layout_number}.json").read_text(encoding="utf-8")
        )
        images = list(vision.iter_images(root / "kit" / "fixtures" / f"{page_id}.png"))
        if len(images) != 1:
            raise ValueError(f"{page_id}: expected exactly one image")
        _, image = images[0]
        page = vision.extract(image, layout, reader)
        page = analyze(page, layout["date_format"], layout["time_format"])
        diagnostics, flagged = [], set()
        seen = set()
        for cell in page["cells"]:
            if cell["kind"] != "flight":
                continue
            row = cell["row"]
            if type(row) is not int or row < 1:
                raise ValueError(f"{page_id}: invalid flight row")
            flight_id = f"{page_id}.{row:02d}"
            key = (flight_id, cell["field"])
            if key in seen:
                raise ValueError(f"{page_id}: duplicate flight cell {key}")
            seen.add(key)
            value = cell["value"]
            invalid = value is None and bool(cell["raw"].strip())
            if invalid:
                value = {"invalid_raw": cell["raw"]}
            predicted.setdefault(flight_id, {})[cell["field"]] = value
            if cell["flags"] or invalid:
                flagged.add(flight_id)
                diagnostics.append({
                    "id": flight_id, "field": cell["field"],
                    "flags": cell["flags"], "invalid_raw": invalid,
                })
        pages[page_id] = {
            "format": layout_number, "reconciliation": page["reconciliation"],
            "critical_diagnostics": diagnostics, "flagged_ids": sorted(flagged),
        }

    gold = json.loads((root / "kit" / "gold.json").read_text(encoding="utf-8"))
    summary = evaluate(gold, predicted)
    formats = {}
    for number in range(1, 4):
        prefixes = {key for key, value in pages.items() if value["format"] == number}
        formats[str(number)] = evaluate(
            {key: value for key, value in gold.items() if key.split(".")[0] in prefixes},
            {key: value for key, value in predicted.items() if key.split(".")[0] in prefixes},
        )
    for page_id, details in pages.items():
        wrong = [key for key in summary["errors"] if key.startswith(page_id + ".")]
        details["total_duration_error_ids"] = [
            key for key in summary["total_duration_error_ids"] if key.startswith(page_id + ".")
        ]
        details["wrong_without_cell_flag_ids"] = [
            key for key in wrong if key not in details["flagged_ids"]
        ]
    report = {"summary": summary, "formats": formats, "pages": pages}
    with args.out.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(" ".join(
        f"{name}={summary[name]['correct']}/{summary[name]['total']}"
        for name in ("rows", "nonempty", "cells")
    ))


if __name__ == "__main__":
    main()
