"""Fixture-only benchmark. Requires local tesseract with English, Python 3.10+."""

import csv
import io
import json
import subprocess
from datetime import datetime
from decimal import Decimal
from pathlib import Path


def parse(col, s, g):
    s = s.strip()
    if not s:
        return None
    try:
        if col == "date":
            return (
                datetime.strptime(s, ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"][g])
                .date()
                .isoformat()
            )
        if col == "landings":
            return int(s)
        if col in ["total", "pic", "night"]:
            if g == 1:
                h, m = s.split(":")
                if not 0 <= int(m) < 60:
                    return s
                return int(h) * 60 + int(m)
            n = Decimal(s.replace(",", ".")) * 60
            return int(n) if n == int(n) else s
    except (ValueError, ArithmeticError):
        pass
    return s


if __name__ == "__main__":
    root = Path(__file__).parent
    results = {}
    for f in sorted((root / "fixtures").glob("p*.png")):
        g = (int(f.stem[1:]) - 1) // 8
        names = [
            "date tail from to total pic night landings",
            "date from to tail landings night pic total",
            "tail date from to pic night total landings",
        ][g].split()
        arr = [[[] for j in names] for i in range(12)]
        raw = subprocess.check_output(
            ["tesseract", str(f), "stdout", "-l", "eng", "tsv"]
        )
        for t in csv.DictReader(
            io.StringIO(raw.decode()), delimiter="\t", quoting=csv.QUOTE_NONE
        ):
            if t["level"] != "5":
                continue
            x = (int(t["left"]) + int(t["width"]) / 2) / 1.7
            y = (int(t["top"]) + int(t["height"]) / 2) / 1.7
            i, j = int((y - 122) // 32), int((x - 40) // 115)
            if 0 <= i < 12 and 0 <= j < 8:
                arr[i][j].append(t["text"])
        for i, row in enumerate(arr):
            results[f"{f.stem}.{i + 1:02}"] = {
                k: parse(k, "".join(v), g) for k, v in zip(names, row)
            }
    (root / "baseline.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
