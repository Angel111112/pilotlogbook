"""Python 3.10+; compare extraction results, without network."""

import json
import sys
from collections import Counter
from pathlib import Path


def read(path):
    def unique(pairs):
        d = {}
        for k, v in pairs:
            if k in d:
                raise ValueError(f"duplicate key: {k}")
            d[k] = v
        return d

    return json.loads(
        Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique
    )


def score(actual):
    expected = read(Path(__file__).with_name("gold.json"))
    count = Counter()
    errors = []
    for key, row in expected.items():
        values = actual.get(key, {})
        if not isinstance(values, dict):
            raise ValueError(key)  # noqa: TRY004 - invalid JSON row, not a Python argument
        for col, v in row.items():
            count["cells"] += 1
            group = "empty" if v is None else "filled"
            count[group] += 1
            a = values.get(col, "__missing__")
            if type(a) == type(v) and a == v:
                count["ok"] += 1
                count[group + "_ok"] += 1
            else:
                errors.append([key, col, v, a])
        count["extra_fields"] += len(values.keys() - row.keys())
    count["missing_rows"] = len(expected.keys() - actual.keys())
    count["extra_rows"] = len(actual.keys() - expected.keys())
    return dict(count), errors


if __name__ == "__main__":
    count, errors = score(read(sys.argv[1]))
    print(json.dumps(count, indent=2))
    print("First mismatches [row, column, expected, actual]", errors[:10])
    sys.exit(int(bool(errors or count["extra_rows"] or count["extra_fields"])))
