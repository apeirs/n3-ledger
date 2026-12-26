import unittest

from n3ledger.timefind import DAY_MS, block_span, day_range, parse_day, when, windows


class TimeTests(unittest.TestCase):
    def test_an_end_time_covers_its_whole_second(self):
        # TestNet block 21,828,466 has time 1797175577121, shown as 15:26:17Z: --to with that time must include it
        lo, hi = day_range("2026-12-13T15:19:21Z", "2026-12-13T15:26:17Z")
        self.assertTrue(lo <= 1797175577121 <= hi)
        self.assertEqual(day_range("2026-12-13", "2026-12-13T15:26:17.100Z")[1], 1797175577100)
        for end in ("2026-12-13T15:26:17.1Z", "2026-12-13T15:26:17.1000000Z"):
            self.assertEqual(day_range("2026-12-13", end)[1], 1797175577100)

    def test_to_is_inclusive_whole_day(self):
        lo, hi = day_range("2026-11-24", "2026-11-27")
        self.assertEqual(lo, parse_day("2026-11-24"))
        self.assertEqual(hi, parse_day("2026-11-28") - 1)

    def test_times_are_utc_and_exact(self):
        self.assertEqual(day_range("2026-12-01T00:00Z", "2026-12-01T01:00Z")[1] - parse_day("2026-12-01"), 3_600_999)

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            day_range("2026-11-28", "2026-11-27")
        with self.assertRaises(ValueError):
            parse_day("24.11.2026")

    def test_dates_far_from_today(self):  # someone who wants everything; Windows' own clock functions refuse these
        lo, hi = day_range("1960-01-01", "9999-12-31")
        self.assertEqual((when(lo), when(hi)), ("1960-01-01 00:00:00Z", "9999-12-31 23:59:59Z"))

    def test_windows_are_disjoint_and_cover_the_range(self):
        lo, hi = day_range("2025-01-01", "2025-12-31")
        ws = windows(lo, hi, 30)
        self.assertEqual(ws[0][0], lo)
        self.assertEqual(ws[-1][1], hi)
        for (a, b), (c, _d) in zip(ws, ws[1:]):
            self.assertEqual(c, b + 1)
        self.assertTrue(all(b - a < 30 * DAY_MS for a, b in ws))
        self.assertEqual(len(ws), 13)  # 365 days

    def test_a_range_past_the_newest_block_is_unfinished(self):
        class Chain:  # blocks 0..100, one per second
            def call(self, _method, _params=()):
                return 101

            def batch(self, reqs, lane=0):
                return [{"time": 1000 * p[0]} for _m, p in reqs]
        self.assertEqual(block_span(Chain(), 10_000, 50_500), (10, 10_000, 50, 50_000, False))
        self.assertEqual(block_span(Chain(), 10_000, 100_000), (10, 10_000, 100, 100_000, False))
        self.assertEqual(block_span(Chain(), 10_000, 100_001), (10, 10_000, 100, 100_000, True))

    def test_short_range_is_one_window(self):
        lo, hi = day_range("2026-11-24", "2026-11-27")
        self.assertEqual(windows(lo, hi), [(lo, hi)])


if __name__ == "__main__":
    unittest.main()
