"""One fixed, offline, paired-reading trial on manually selected handwriting.

No tuning, voting against labels, digit repair, or conversion of dash rows to zero.
Only a terminal Norwegian minute mark may be removed for comparison.
"""

import argparse
import hashlib
import io
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments" / "transfer"
VARIANTS = ("as_is", "processed")
SPECS = {
    "soviet": (9, ["hour", "minute"]),
    "rees": (6, ["elapsed_minutes"]),
}


def sample_dir():
    from pilotlog import public

    return public.local_base() / "samples"


def comparison_parts(source, parts):
    """Preserve all characters/zeroes except a single terminal minute mark."""
    result = list(parts)
    if source == "rees" and len(result) == 1:
        match = re.fullmatch(r"([0-9]+)['′’]", result[0])
        if match:
            result[0] = match[1]
    return result


def _metric(correct, total):
    return {"correct": correct, "total": total,
            "accuracy": correct / total if total else None}


def _agreement(total, matched, correct):
    return {"total": total, "matched": matched, "correct": correct,
            "wrong": matched - correct,
            "accuracy": correct / total if total else None}


def evaluate(source, rows, reference):
    """Score complete literal rows; blank or unmatched readings are errors."""
    if set(rows) != set(reference):
        raise ValueError("Row identifiers differ from reference")
    width = len(SPECS[source][1])
    groups = {"durations": [], "dashes": []}
    for key, expected in reference.items():
        if (not isinstance(expected, list) or len(expected) != width
                or any(not isinstance(value, str) for value in expected)):
            raise ValueError("Invalid reference row")
        dash = source == "soviet" and expected == ["-", "-"]
        if not dash:
            if any(not re.fullmatch(r"[0-9]+", value) for value in expected):
                raise ValueError("Non-digit duration in reference")
            if source == "soviet" and not re.fullmatch(r"[0-5][0-9]", expected[1]):
                raise ValueError("Reference minutes must retain two digits")
        predictions = {
            variant: comparison_parts(source, [cell["raw"] for cell in rows[key][variant]])
            for variant in VARIANTS
        }
        correct = {
            variant: len(predictions[variant]) == width
            and all(predictions[variant]) and predictions[variant] == expected
            for variant in VARIANTS
        }
        matched = (
            len(predictions["as_is"]) == width
            and all(predictions["as_is"])
            and predictions["as_is"] == predictions["processed"]
        )
        rows[key].update({
            "reference": expected, "kind": "dash" if dash else "duration",
            "comparison": predictions, "correct": correct,
            "agreement": {"matched": matched,
                          "correct": matched and correct["as_is"]},
        })
        groups["dashes" if dash else "durations"].append(rows[key])
    summary = {"agreement": {}}
    for kind, members in groups.items():
        total = len(members)
        summary[kind] = {
            variant: _metric(sum(row["correct"][variant] for row in members), total)
            for variant in VARIANTS
        }
        summary["agreement"][kind] = _agreement(
            total, sum(row["agreement"]["matched"] for row in members),
            sum(row["agreement"]["correct"] for row in members),
        )
    return summary


def _preflight(samples, manifest, images):
    from PIL import Image

    if set(manifest) != set(SPECS):
        raise ValueError("Expected exactly the two fixed transfer sources")
    metadata = {}
    for source, (count, columns) in SPECS.items():
        spec = manifest[source]
        if spec["columns"] != columns or set(spec["boxes"]) != {
            f"{n:02d}" for n in range(1, count + 1)
        }:
            raise ValueError("Unexpected columns or selected row identifiers")
        filename = spec["file"]
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise ValueError("Source filename must be a basename")
        payload = (samples / filename).read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != spec["sha256"]:
            raise ValueError(f"SHA256 mismatch: {source}")
        # Decode the hashed snapshot, not a second potentially changed file.
        with Image.open(io.BytesIO(payload)) as original:
            image = original.convert("RGB")
        images[source] = image
        for boxes in spec["boxes"].values():
            if not isinstance(boxes, list) or len(boxes) != len(columns):
                raise ValueError("Box count does not match columns")
            for box in boxes:
                if (not isinstance(box, list) or len(box) != 4
                        or any(type(value) is not int for value in box)):
                    raise ValueError("Box boundaries must be four pixel integers")
                left, top, right, bottom = box
                if not (0 <= left < right <= image.width
                        and 0 <= top < bottom <= image.height):
                    raise ValueError(f"Box outside image bounds: {source}")
        metadata[source] = {
            "file": filename, "sha256": digest, "size": list(image.size),
            "columns": columns, "boxes": spec["boxes"], "rows": {},
        }
    return metadata


def _processed(crop):
    from PIL import Image, ImageOps

    gray = ImageOps.autocontrast(crop.convert("L"))
    enlarged = gray.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS)
    try:
        return ImageOps.expand(enlarged.convert("RGB"), border=16, fill="white")
    finally:
        gray.close()
        enlarged.close()


def _read(reader, image):
    raw, confidence = reader(image)
    confidence = float(confidence)
    if not isinstance(raw, str) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("Reader must return raw text and finite confidence in [0, 1]")
    return {"raw": raw, "confidence": confidence}


def run(samples=None, boxes_path=EXPERIMENT / "boxes.json",
        reference_path=EXPERIMENT / "reference.json"):
    """Block network, validate every crop, read twice, only then load labels."""
    from pilotlog import __main__ as cli

    cli._block_network()
    from pilotlog import vision

    samples = sample_dir() if samples is None else samples
    boxes_bytes = Path(boxes_path).read_bytes()
    manifest = json.loads(boxes_bytes)
    images = {}
    try:
        sources = _preflight(Path(samples), manifest, images)
        reader = vision.make_reader()  # Exactly one engine for both sources/variants.
        recognition_calls = 0
        for source, spec in manifest.items():
            for key, boxes in spec["boxes"].items():
                row = {variant: [] for variant in VARIANTS}
                for box in boxes:
                    with images[source].crop(tuple(box)) as crop:
                        row["as_is"].append(_read(reader, crop))
                        with _processed(crop) as processed:
                            row["processed"].append(_read(reader, processed))
                    recognition_calls += 2
                sources[source]["rows"][key] = row
    finally:
        for image in images.values():
            image.close()

    # Deliberately the first access to reference bytes occurs after ALL OCR.
    reference_bytes = Path(reference_path).read_bytes()
    reference = json.loads(reference_bytes)
    if set(reference) != set(sources):
        raise ValueError("Unexpected sources in reference")
    for source, data in sources.items():
        data.update(evaluate(source, data["rows"], reference[source]))
    if (sources["soviet"]["durations"]["as_is"]["total"] != 7
            or sources["soviet"]["dashes"]["as_is"]["total"] != 2
            or sources["rees"]["durations"]["as_is"]["total"] != 6):
        raise ValueError("Reference must contain 7 Soviet durations, 2 dash rows, 6 Norwegian durations")
    aggregate = {}
    for kind in ("durations", "dashes"):
        metrics = [data["agreement"][kind] for data in sources.values()]
        aggregate[kind] = _agreement(
            sum(metric["total"] for metric in metrics),
            sum(metric["matched"] for metric in metrics),
            sum(metric["correct"] for metric in metrics),
        )
    return {
        "protocol": {
            "network_blocked": True, "reader_instances": 1,
            "recognition_calls": recognition_calls, "reference_loaded_after_ocr": True,
            "processed": {"contrast": "PIL.ImageOps.autocontrast grayscale cutoff=0",
                          "scale": 3, "resampling": "LANCZOS", "white_border_pixels": 16},
            "comparison": "Exact strings including zeroes; only terminal ' / ′ / ’ on rees removed",
            "agreement": "Nonempty full-row equality; missing/unmatched are errors; no label selection",
        },
        "boxes_sha256": hashlib.sha256(boxes_bytes).hexdigest(),
        "reference_sha256": hashlib.sha256(reference_bytes).hexdigest(),
        "sources": sources, "aggregate_agreement": aggregate,
    }


def main(argv=None):
    from pilotlog import __main__ as cli

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="New JSON file; never overwritten")
    args = parser.parse_args(argv)
    try:
        output = cli._local(args.out)
        if output.exists():
            raise FileExistsError(f"Output already exists: {output}")
        report = run()
        cli._write_json(output, report)  # Exclusive creation also guards races.
        print(str(output))
        return 0
    except (OSError, ValueError, TypeError, RuntimeError) as error:
        print(f"pilotlog.transfer: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
