import copy
import unittest

from pilotlog.core import analyze


def cell(row, field, raw, kind="flight", confidence=0.99):
    return {
        "row": row, "field": field, "kind": kind,
        "bbox": [0, 0, 10, 10], "raw": raw, "confidence": confidence,
    }


def page(total="1.0", printed="1.0"):
    cells = [
        cell(1, "date", "2026-12-20"),
        cell(1, "tail", "N123"),
        cell(1, "total", total),
    ]
    if printed is not None:
        cells.append(cell(2, "total", printed, "page_total"))
    return {"size": [100, 100], "cells": cells, "page": 1}


class CoreTests(unittest.TestCase):
    def test_copy_and_match(self):
        source = page()
        before = copy.deepcopy(source)
        result = analyze(source, "ymd", "decimal")
        self.assertEqual(source, before)
        self.assertEqual(result["cells"][2]["value"], 3600)
        self.assertEqual(result["page"], 1)
        self.assertEqual(result["reconciliation"], {
            "status": "match", "sum_seconds": 3600,
            "printed_seconds": 3600, "delta_seconds": 0,
        })

    def test_dates_are_strict_and_format_sensitive(self):
        for fmt, raw, expected in [
            ("mdy", "03/04/2026", "2026-03-04"),
            ("dmy", "03/04/2026", "2026-04-03"),
            ("ymd", "2024-02-29", "2024-02-29"),
            ("ymd", "2026-02-29", None),
            ("dmy", "3/04/2026", None),
        ]:
            with self.subTest(fmt=fmt, raw=raw):
                p = page()
                p["cells"][0]["raw"] = raw
                self.assertEqual(analyze(p, fmt, "decimal")["cells"][0]["value"],
                                 expected)

    def test_duration_formats(self):
        for fmt, raw, expected in [
            ("decimal", "1,25", 4500),
            ("decimal", ".5", None),
            ("decimal", "0.001", None),
            ("decimal", "0", 0),
            ("hm", "27:05", 97500),
            ("hm", "1:60", None),
            ("hm_dot", ".30", 1800),
            ("hm_dot", "27.05", 97500),
            ("hm_dot", "17", None),
            ("unknown", "1.0", None),
        ]:
            with self.subTest(fmt=fmt, raw=raw):
                result = analyze(page(raw), "ymd", fmt)
                self.assertEqual(result["cells"][2]["value"], expected)
                if expected is None:
                    self.assertTrue(result["cells"][2]["flags"])

    def test_invalid_decimal_and_missing_punctuation(self):
        for raw in ["26", "17", "-1", "+1", "10%", "1e2", "1,2.3", ""]:
            with self.subTest(raw=raw):
                result = analyze(page(raw), "ymd", "decimal")
                self.assertIsNone(result["cells"][2]["value"])
                self.assertEqual(result["reconciliation"]["status"], "incomplete")

    def test_over_24_hours_and_p24_like_mismatch(self):
        p = page("12.0", "24.0")
        p["cells"].insert(3, cell(2, "date", "2026-12-21"))
        p["cells"].insert(4, cell(2, "tail", "N123"))
        p["cells"].insert(5, cell(2, "total", "14.0"))
        p["cells"][-1]["row"] = 3
        # Explicit decimal punctuation permits long flight durations.
        r = analyze(p, "ymd", "decimal")["reconciliation"]
        self.assertEqual(r, {
            "status": "mismatch", "sum_seconds": 93600,
            "printed_seconds": 86400, "delta_seconds": -7200,
        })

    def test_mismatch_requests_original_check_on_duration_details_only(self):
        for printed, status in [("4.0", "mismatch"), ("3.0", "match")]:
            with self.subTest(status=status):
                p = page("1.0", printed)
                p["cells"][-1]["row"] = 3
                p["cells"] += [
                    cell(1, "pic", "0"), cell(1, "night", ""),
                    cell(1, "from", "AAA"), cell(1, "to", "BBB"),
                    cell(1, "landings", "1"),
                    cell(2, "date", "2026-12-21"), cell(2, "tail", "N456"),
                    cell(2, "total", "2.0"), cell(2, "pic", ""),
                    cell(2, "night", "0.5"),
                ]
                before = copy.deepcopy(p)
                result = analyze(p, "ymd", "decimal")
                self.assertEqual(p, before)
                self.assertEqual(result["reconciliation"], {
                    "status": status, "sum_seconds": 10800,
                    "printed_seconds": 14400 if status == "mismatch" else 10800,
                    "delta_seconds": 3600 if status == "mismatch" else 0,
                })
                self.assertEqual([c["raw"] for c in result["cells"]],
                                 [c["raw"] for c in before["cells"]])
                self.assertEqual([c["value"] for c in result["cells"]], [
                    "2026-12-20", "N123", 3600,
                    14400 if status == "mismatch" else 10800,
                    0, None, "AAA", "BBB", 1, "2026-12-21", "N456",
                    7200, None, 1800,
                ])
                review_flag = "reconciliation_check_original"
                self.assertEqual(review_flag in result["flags"], status == "mismatch")
                for c in result["cells"]:
                    detail = (c["kind"] == "flight" and
                              (c["field"] == "total" or
                               (c["field"] in ("pic", "night") and c["raw"] != "")))
                    self.assertEqual(review_flag in c["flags"],
                                     status == "mismatch" and detail)
                self.assertEqual("total_mismatch" in result["cells"][3]["flags"],
                                 status == "mismatch")

    def test_incomplete_reconciliation_requests_duration_review_without_zeroes(self):
        for problem in ("invalid_total", "missing_total", "invalid_printed"):
            with self.subTest(problem=problem):
                p = page("bad" if problem == "invalid_total" else "1.0",
                         "bad" if problem == "invalid_printed" else "3.0")
                p["cells"][-1]["row"] = 3
                p["cells"] += [
                    cell(1, "pic", "0.5"), cell(1, "night", ""),
                    cell(2, "date", "2026-12-21"), cell(2, "tail", "N456"),
                    cell(2, "total", "2.0"), cell(2, "pic", ""),
                    cell(2, "night", "0"),
                ]
                if problem == "missing_total":
                    del p["cells"][2]
                before = copy.deepcopy(p)
                result = analyze(p, "ymd", "decimal")
                self.assertEqual(p, before)
                self.assertEqual(len(result["cells"]), len(before["cells"]))
                self.assertEqual(result["reconciliation"], {
                    "status": "incomplete",
                    "sum_seconds": 10800 if problem == "invalid_printed" else None,
                    "printed_seconds": None if problem == "invalid_printed" else 10800,
                    "delta_seconds": None,
                })
                self.assertIn("reconciliation_incomplete", result["flags"])
                self.assertNotIn("reconciliation_check_original", result["flags"])
                for c, original in zip(result["cells"], before["cells"]):
                    self.assertEqual(c["raw"], original["raw"])
                    duration = c["field"] in ("total", "pic", "night")
                    self.assertEqual("reconciliation_incomplete" in c["flags"],
                                     duration and (c["field"] == "total" or c["raw"] != ""))
                    if c["raw"] in ("bad", ""):
                        self.assertIsNone(c["value"])
                    elif duration:
                        self.assertEqual(c["value"], {
                            "0": 0, "0.5": 1800, "1.0": 3600,
                            "2.0": 7200, "3.0": 10800,
                        }[c["raw"]])

    def test_missing_physical_row_is_incomplete_even_when_remaining_totals_match(self):
        p = page("1.0", "2.0")
        p["cells"][-1]["row"] = 4
        p["cells"] += [
            cell(3, "date", "2026-12-22"), cell(3, "tail", "N456"),
            cell(3, "total", "1.0"), cell(3, "pic", "0.5"),
            cell(3, "night", ""),
        ]
        before = copy.deepcopy(p)
        result = analyze(p, "ymd", "decimal")
        self.assertEqual(p, before)
        self.assertEqual(len(result["cells"]), len(before["cells"]))
        self.assertEqual(result["reconciliation"], {
            "status": "incomplete", "sum_seconds": None,
            "printed_seconds": 7200, "delta_seconds": None,
        })
        self.assertIn("missing_flight_rows", result["flags"])
        self.assertIn("reconciliation_incomplete", result["flags"])
        self.assertNotIn("reconciliation_check_original", result["flags"])
        self.assertNotIn("total_mismatch", result["flags"])
        for c, original in zip(result["cells"], before["cells"]):
            self.assertEqual(c["row"], original["row"])
            self.assertEqual(c["raw"], original["raw"])
            self.assertNotEqual(c["row"], 2)
            self.assertEqual("reconciliation_incomplete" in c["flags"],
                             c["field"] in ("total", "pic"))
        self.assertEqual([c["value"] for c in result["cells"]], [
            "2026-12-20", "N123", 3600, 7200,
            "2026-12-22", "N456", 3600, 1800, None,
        ])

    def test_categories_are_not_added(self):
        p = page()
        p["cells"] += [cell(1, "pic", "1.5"), cell(1, "night", "2.0")]
        r = analyze(p, "ymd", "decimal")
        self.assertEqual(r["reconciliation"]["sum_seconds"], 3600)
        self.assertIn("pic_exceeds_total", r["flags"])
        self.assertIn("night_exceeds_total", r["flags"])

    def test_duplicates_conflicts_and_unknown_fields(self):
        p = page()
        p["cells"] += [
            cell(1, "total", "2.0"),
            cell(1, "custom", "original"),
            cell(3, "total", "1.0", "other"),
        ]
        r = analyze(p, "ymd", "decimal")
        self.assertIn("duplicate_key", r["flags"])
        self.assertIn("conflict", r["flags"])
        self.assertIn("unknown_field", r["cells"][-2]["flags"])
        self.assertEqual(r["cells"][-2]["raw"], "original")
        self.assertIn("unknown_kind", r["cells"][-1]["flags"])
        self.assertEqual(r["reconciliation"]["status"], "incomplete")

    def test_missing_low_confidence_and_landings(self):
        p = {"size": [10, 10], "cells": [
            cell(1, "landings", "0", confidence=0.2),
            cell(1, "night", ""),
        ]}
        r = analyze(p, "ymd", "decimal")
        self.assertEqual(r["cells"][0]["value"], 0)
        self.assertIn("low_confidence", r["cells"][0]["flags"])
        for flag in ["missing_date", "missing_tail", "missing_total"]:
            self.assertIn(flag, r["flags"])
        self.assertIsNone(r["cells"][1]["value"])
        self.assertEqual(r["reconciliation"]["status"], "not_available")

    def test_no_flights_and_multiple_printed_totals(self):
        p = {"size": [10, 10], "cells": []}
        self.assertIn("no_flight_rows", analyze(p, "ymd", "decimal")["flags"])
        p = page()
        p["cells"].append(cell(3, "total", "2.0", "page_total"))
        r = analyze(p, "ymd", "decimal")
        self.assertIn("conflicting_totals", r["flags"])
        self.assertEqual(r["reconciliation"]["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
