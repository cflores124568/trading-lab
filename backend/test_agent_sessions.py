from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from agent_sessions import SessionGap, mnq_session

DAY = date(2024, 3, 11)


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.parquet"

    def rows(self, day=DAY):
        start = datetime.combine(day, time(9, 30))
        for i in range(-1, 391):
            price = (100 + i) * 10**9
            yield dict(ts_event=start + timedelta(minutes=i), symbol="MNQ.c.0",
                       open=price, high=price + 10**9, low=price - 10**9,
                       close=price + 250_000_000, volume=i + 1)

    def stream(self, rows, day=DAY):
        pq.write_table(pa.Table.from_pylist(list(rows)), self.path)
        return mnq_session(day, self.path)

    def test_alignment_and_prices(self):
        events = list(self.stream(self.rows()))
        self.assertEqual(len(events), 390)
        self.assertEqual(events[0].minute.start.time(), time(9, 30))
        self.assertEqual(events[-1].minute.end.time(), time(16))
        for n, event in enumerate(events, 1):
            self.assertEqual(event.five is not None, n % 5 == 0)
            self.assertEqual(event.fifteen is not None, n % 15 == 0)
        bar = events[4].five
        self.assertEqual((bar.open, bar.high, bar.low, bar.close, bar.volume),
                         (100, 105, 99, 104.25, 15))
        self.assertEqual(events[14].fifteen.volume, 120)
        self.assertEqual(events[29].fifteen.start.time(), time(9, 45))

    def test_cash_holiday_short_day_and_dst(self):
        for day in (date(2024, 7, 4), date(2024, 3, 10)):
            self.assertEqual(list(mnq_session(day, self.path)), [])
        short = date(2024, 11, 29)
        events = list(self.stream(self.rows(short), short))
        self.assertEqual(len(events), 210)
        self.assertEqual(events[-1].fifteen.end.time(), time(13))
        for day, offset in [(date(2024, 3, 8), -5), (DAY, -4)]:
            first = next(self.stream(self.rows(day), day))
            self.assertEqual(first.minute.start.utcoffset(), timedelta(hours=offset))

    def test_future_isolation(self):
        rows = list(self.rows())
        before = list(self.stream(rows))
        rows[16]["high"] *= 2
        after = list(self.stream(rows))
        self.assertEqual(before[:15], after[:15])
        self.assertNotEqual(before[19].five, after[19].five)

    def test_missing_duplicate_and_truncated(self):
        rows = list(self.rows())
        for bad in (rows[:6] + rows[7:], rows[:6] + rows[5:], rows[:6]):
            stream = self.stream(bad)
            for _ in range(5):
                next(stream)
            with self.assertRaises(SessionGap):
                next(stream)

    def test_missing_cash_window_is_not_a_holiday(self):
        friday = date(2024, 3, 15)
        monday = date(2024, 3, 18)
        rows = [next(self.rows(friday)), *self.rows(monday)]
        with self.assertRaises(SessionGap):
            list(self.stream(rows, friday))
        first = next(mnq_session(monday, self.path))
        self.assertIsNone(first.five)
        self.assertIsNone(first.fifteen)

    def test_invalid_values(self):
        for change in (dict(symbol="MES.c.0"), dict(low=0), dict(volume=-1),
                       dict(close=None), dict(high=1)):
            rows = list(self.rows())
            rows[1].update(change)
            with self.assertRaises(ValueError):
                next(self.stream(rows))
