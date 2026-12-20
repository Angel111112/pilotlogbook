import unittest

import compare


class Comparison(unittest.TestCase):
    def test_digits_not_flight_time(self):
        self.assertEqual(compare.digits(" .05 "), "05")
        self.assertEqual(compare.digits("1:35"), "135")
        self.assertEqual(compare.digits("1,35"), "135")
        self.assertNotEqual(compare.digits("1O.5"), "15")
        self.assertIsNone(compare.digits(""))

    def test_include_blanks_exclude_uncertain(self):
        ref = {"a": "05", "b": "01", "c": None, "d": "10"}
        pred = {
            key: {"a": ".05", "b": "", "c": "", "d": "70"} for key in compare.ENGINES
        }
        checks = compare.score(ref, pred)
        self.assertEqual(checks["scored"], 3)
        self.assertEqual(checks["skipped"], 1)
        self.assertEqual(checks["matches"][compare.ENGINES[0]], 1)
        self.assertEqual(checks["agree_nonempty"], 2)
        self.assertEqual(checks["agree_wrong"], 1)

    def test_missing_and_extra_keys_are_errors(self):
        with self.assertRaises(ValueError):
            compare.score({"a": "05"}, {key: {"b": "05"} for key in compare.ENGINES})


if __name__ == "__main__":
    unittest.main()
