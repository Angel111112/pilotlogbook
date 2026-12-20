import pytest

from pilotlog.synthetic import evaluate


def row(**changes):
    return dict(date="2023-01-01", tail="N101EX", **{"from": "KPDX"},
                to="KOAK", total=54, pic=None, night=18, landings=0) | changes


def prediction(**changes):
    return row(total=3240, night=1080) | changes


def test_perfect_counts_include_zero_but_exclude_null():
    result = evaluate({"p01.01": row()}, {"p01.01": prediction()})
    assert result["rows"] == {"correct": 1, "total": 1}
    assert result["nonempty"] == {"correct": 7, "total": 7}
    assert result["cells"] == {"correct": 8, "total": 8}
    assert result["per_field"]["pic"] == {"correct": 1, "total": 1}


@pytest.mark.parametrize("value", [54, 3240.0, True, "3240", None])
def test_duration_requires_integer_seconds(value):
    result = evaluate({"p01.01": row()}, {"p01.01": prediction(total=value)})
    assert result["cells"]["correct"] == 7
    assert result["total_duration_error_ids"] == ["p01.01"]


@pytest.mark.parametrize("field,value", [("tail", "n101ex"), ("landings", False)])
def test_no_substitutions(field, value):
    result = evaluate({"p01.01": row()}, {"p01.01": prediction(**{field: value})})
    assert result["rows"]["correct"] == 0


def test_empty_and_invalid_are_distinct():
    gold = {"p01.01": row()}
    assert evaluate(gold, {"p01.01": prediction()})["cells"]["correct"] == 8
    for invalid in ("", {"invalid_raw": "illegible"}):
        result = evaluate(gold, {"p01.01": prediction(pic=invalid)})
        assert result["cells"]["correct"] == 7
        assert result["nonempty"] == {"correct": 7, "total": 7}


def test_missing_field_is_not_null():
    predicted = prediction()
    del predicted["pic"]
    assert evaluate({"p01.01": row()}, {"p01.01": predicted})["cells"]["correct"] == 7


def test_missing_and_extra_rows_are_errors():
    result = evaluate({"p01.01": row()}, {"p02.01": prediction()})
    assert result["missing_rows"] == ["p01.01"]
    assert result["extra_rows"] == ["p02.01"]
    assert result["rows"] == {"correct": 0, "total": 2}
    assert result["cells"] == {"correct": 0, "total": 16}
    assert result["nonempty"] == {"correct": 0, "total": 7}


def test_empty_input_has_explicit_zero_denominators():
    result = evaluate({}, {})
    assert result["cells"] == result["nonempty"] == result["rows"] == {
        "correct": 0, "total": 0
    }
