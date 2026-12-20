"""Score digit sequences only. No duration conversion or digit correction."""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENGINES = ("tesseract", "rapidocr")


def digits(text):
    value = re.sub(r"[\s.,:]", "", text)
    return value if re.fullmatch(r"[0-9]+", value) else None


def score(reference, predicted):
    if set(predicted) != set(ENGINES) or any(
        set(p) != set(reference) for p in predicted.values()
    ):
        raise ValueError("Different cell or engine identifiers")
    labeled = {k: v for k, v in reference.items() if v is not None}
    matches = {e: 0 for e in ENGINES}
    agree = wrong = 0
    for k, v in labeled.items():
        answers = {e: digits(predicted[e][k]) for e in ENGINES}
        for engine, guess in answers.items():
            matches[engine] += guess == v
        a, b = answers.values()
        if a is not None and a == b:
            agree += 1
            wrong += a != v
    return {
        "scored": len(labeled),
        "skipped": len(reference) - len(labeled),
        "matches": matches,
        "agree_nonempty": agree,
        "agree_wrong": wrong,
    }


def unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("Duplicate key")
    return dict(items)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "predictions", nargs="?", type=Path, default=ROOT / "predictions.json"
    )
    args = p.parse_args()
    ref, results = [
        json.loads(path.read_text("utf-8-sig"), object_pairs_hook=unique)
        for path in (ROOT / "reference.json", args.predictions)
    ]
    print(json.dumps(score(ref, results), indent=2))
