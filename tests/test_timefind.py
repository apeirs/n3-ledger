import unittest

from n3ledger.timefind import DAY_MS, day_range, parse_day, windows


class TimeTests(unittest.TestCase):
    def test_to_is_inclusive_whole_day(self):
        lo, hi = day_range("2026-11-24", "2026-11-27")
        self.assertEqual(lo, parse_day("2026-11-24"))
        self.assertEqual(hi, parse_day("2026-11-28") - 1)

    def test_times_are_utc_and_exact(self):
        self.assertEqual(day_range("2026-12-01T00:00Z", "2026-12-01T01:00Z")[1] - parse_day("2026-12-01"), 3_600_000)

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            day_range("2026-11-28", "2026-11-27")
        with self.assertRaises(ValueError):
            parse_day("24.11.2026")

    def test_windows_are_disjoint_and_cover_the_range(self):
        lo, hi = day_range("2025-01-01", "2025-12-31")
        ws = windows(lo, hi, 30)
        self.assertEqual(ws[0][0], lo)
        self.assertEqual(ws[-1][1], hi)
        for (a, b), (c, _d) in zip(ws, ws[1:]):
            self.assertEqual(c, b + 1)
        self.assertTrue(all(b - a < 30 * DAY_MS for a, b in ws))
        self.assertEqual(len(ws), 13)  # 365 days

    def test_short_range_is_one_window(self):
        lo, hi = day_range("2026-11-24", "2026-11-27")
        self.assertEqual(windows(lo, hi), [(lo, hi)])


if __name__ == "__main__":
    unittest.main()
