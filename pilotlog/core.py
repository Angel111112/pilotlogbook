"""Pure parsing and reconciliation of OCR flight-log pages."""

import re
from copy import deepcopy
from datetime import datetime
from typing import cast

_FIELDS = {"date", "tail", "from", "to", "total", "pic", "night", "landings"}
_DURATIONS = {"total", "pic", "night"}
_DATE_FORMATS = {
    "ymd": (r"[0-9]{4}-[0-9]{2}-[0-9]{2}", "%Y-%m-%d"),
    "mdy": (r"[0-9]{2}/[0-9]{2}/[0-9]{4}", "%m/%d/%Y"),
    "dmy": (r"[0-9]{2}/[0-9]{2}/[0-9]{4}", "%d/%m/%Y"),
}


def _duration(raw, fmt, flight):
    if len(raw) > 12:
        return None, "numeric_too_long"
    if fmt == "unknown":
        return None, "unknown_time_format"
    if fmt == "decimal":
        if "." in raw and "," in raw:
            return None, "ambiguous_separator"
        if not re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", raw):
            return None, "invalid_duration"
        if raw.isascii() and raw.isdigit() and raw != "0":
            return None, "missing_decimal_separator"
        # Integer arithmetic avoids float rounding and Decimal context limits.
        parts = re.split(r"[.,]", raw)
        numerator = int("".join(parts)) * 3600
        denominator = 10 ** len(parts[1]) if len(parts) == 2 else 1
        seconds, remainder = divmod(numerator, denominator)
        return (None, "fractional_seconds") if remainder else (seconds, None)
    pattern = r"([0-9]+):([0-9]{2})" if fmt == "hm" else (
        r"([0-9]*)\.([0-9]{2})" if fmt == "hm_dot" else None
    )
    if pattern is None:
        return None, "unknown_time_format"
    match = re.fullmatch(pattern, raw)
    if not match:
        return None, "invalid_duration"
    hours, minutes = match.groups()
    if int(minutes) >= 60:
        return None, "invalid_minutes"
    return int(hours or "0") * 3600 + int(minutes) * 60, None


def analyze(page: dict, date_format: str, time_format: str) -> dict:
    """Return an independent enriched copy; low confidence means below 0.8."""
    out = deepcopy(page)
    out["flags"] = []
    groups: dict[tuple[int, str | None], list[dict]] = {}
    flights = set()
    printed = []

    def flag(name, cells=()):
        if name not in out["flags"]:
            out["flags"].append(name)
        for c in cells:
            if name not in c["flags"]:
                c["flags"].append(name)

    for c in out["cells"]:
        c["value"], c["flags"] = None, []
        row, field, kind = c.get("row"), c.get("field"), c.get("kind")
        raw = c.get("raw")
        confidence = c.get("confidence")
        if (isinstance(confidence, bool)
                or not isinstance(confidence, (int, float))
                or not 0 <= confidence <= 1):
            flag("invalid_confidence", [c])
        elif confidence < 0.8:
            flag("low_confidence", [c])
        valid_row = type(row) is int and row >= 1
        if not valid_row:
            flag("invalid_row", [c])
        if kind not in ("flight", "page_total"):
            flag("unknown_kind", [c])
        elif valid_row:
            groups.setdefault((row, field), []).append(c)
            if kind == "flight":
                flights.add(row)
        if kind == "page_total" and field == "total":
            printed.append(c)
        if field not in _FIELDS:
            flag("unknown_field", [c])
        if not isinstance(raw, str):
            flag("invalid_raw", [c])
            continue
        if raw == "":
            if field not in ("pic", "night") or c["flags"]:
                flag("blank", [c])
            continue
        if field not in _FIELDS:
            continue
        error = None
        if field in _DURATIONS:
            c["value"], error = _duration(raw, time_format, kind == "flight")
            if kind == "flight" and c["value"] is not None and c["value"] > 86400:
                flag("suspicious_duration", [c])
        elif field == "landings":
            if len(raw) > 12:
                error = "numeric_too_long"
            elif re.fullmatch(r"[0-9]+", raw):
                c["value"] = int(raw)
            else:
                error = "invalid_landings"
        elif field == "date":
            spec = _DATE_FORMATS.get(date_format)
            if spec is None:
                error = "unknown_date_format"
            elif re.fullmatch(spec[0], raw):
                try:
                    c["value"] = datetime.strptime(raw, spec[1]).date().isoformat()
                except ValueError:
                    error = "invalid_date"
            else:
                error = "invalid_date"
        elif raw.strip():
            c["value"] = raw
        else:
            error = "blank"
        if error:
            flag(error, [c])

    for entries in groups.values():
        if len(entries) > 1:
            flag("duplicate_key", entries)
            if len({(c["kind"], c["raw"]) for c in entries}) > 1:
                flag("conflict", entries)

    def unique(row, field):
        entries = groups.get((row, field), [])
        if len(entries) == 1 and entries[0]["kind"] == "flight":
            return entries[0]
        return None

    sums: list[int | None] = []
    for row in sorted(flights):
        for field in ("date", "tail", "total"):
            c = unique(row, field)
            if c is None or c["value"] is None:
                flag("missing_" + field, groups.get((row, field), []))
        total = unique(row, "total")
        sums.append(total["value"] if total else None)
        for field in ("pic", "night"):
            category = unique(row, field)
            if (total and category and total["value"] is not None
                    and category["value"] is not None
                    and category["value"] > total["value"]):
                flag(field + "_exceeds_total", [category, total])

    if not flights:
        flag("no_flight_rows")
    missing_rows = bool(flights) and len(flights) != max(flights)
    sum_seconds = (
        sum(cast(list[int], sums))
        if sums and not missing_rows and all(v is not None for v in sums)
        else None
    )
    printed_seconds = printed[0]["value"] if len(printed) == 1 else None
    if len(printed) > 1:
        flag("multiple_page_totals", printed)
        if len({c["raw"] for c in printed}) > 1:
            flag("conflicting_totals", printed)
    # Review requests are not diagnoses: compare durations with the original;
    # a mismatch cannot identify which detail (or printed total) is incorrect.
    duration_details = [
        c for c in out["cells"] if c.get("kind") == "flight" and (
            c.get("field") == "total" or (
                c.get("field") in ("pic", "night")
                and c.get("raw") not in ("", None)
            )
        )
    ]
    delta = None
    if not printed:
        status = "not_available"
    elif sum_seconds is None or printed_seconds is None:
        status = "incomplete"
        flag("reconciliation_incomplete", printed + duration_details)
    else:
        delta = printed_seconds - sum_seconds
        status = "match" if delta == 0 else "mismatch"
        if delta:
            flag("total_mismatch", printed)
            flag("reconciliation_check_original", duration_details)
    # Row IDs are physical positions. A gap prevents a completeness claim even
    # if the observed values match; never invent rows or report a partial sum.
    if missing_rows:
        flag("missing_flight_rows")
        flag("reconciliation_incomplete", printed + duration_details)
    out["reconciliation"] = {
        "status": status,
        "sum_seconds": sum_seconds,
        "printed_seconds": printed_seconds,
        "delta_seconds": delta,
    }
    return out
