from datetime import date, datetime, time, timedelta

import pyarrow as pa
import pyarrow.parquet as pq
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_indicators import mnq_indicators
from agent_sessions import SessionGap

DAY = date(2024, 1, 3)


def replay(path, day=DAY, count=390, change=390, engine=mnq_indicators):
    rows = []
    for i in range(count):
        price = (100 + i + (500 if i >= change else 0)) * 10**9
        rows.append(dict(ts_event=datetime.combine(day, time(9, 30)) + timedelta(minutes=i),
                         symbol="MNQ.c.0", open=price, close=price, high=price + 10**9,
                         low=price - 10**9, volume=i))
    pq.write_table(pa.Table.from_pylist(rows), path)
    return engine(day, path)


class IndicatorTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def test_alignment_and_math(self):
        tmp_path = self.path
        events = list(replay(tmp_path / "regular.parquet"))
        assert len(events) == 390
        assert events[0].minute.vwap is None
        self.assertAlmostEqual(events[2].minute.vwap, (101 + 2 * 102) / 3)
        for name, stride in [("minute", 1), ("five", 5), ("fifteen", 15)]:
            for n, event in enumerate(events, 1):
                value = getattr(event, name)
                if n < stride:
                    assert value is None
                elif n % stride:
                    assert value is getattr(events[n - 2], name)
                else:
                    assert value.bar.end == event.minute.bar.end
                    k = n // stride
                    for period in (9, 21):
                        expected = None if k < period else 99 + n - stride * (period - 1) / 2
                        assert getattr(value, f"sma{period}") == expected
                        self.assertAlmostEqual(getattr(value, f"ema{period}"), expected)
                    self.assertAlmostEqual(value.atr14, None if k < 15 else stride + 1)
                    assert value.rsi14 == (None if k < 16 else 100)
            first = getattr(events[stride - 1], name)
            if stride > 1:
                self.assertAlmostEqual(first.vwap, (100 + stride + 99 + 99 + stride) / 3)


    def test_future_change_and_gap(self):
        tmp_path = self.path
        original = list(replay(tmp_path / "original.parquet"))
        changed = list(replay(tmp_path / "changed.parquet", change=317))
        assert original[:317] == changed[:317]
        assert original[317].minute.ema9 != changed[317].minute.ema9
        stream = replay(tmp_path / "gap.parquet", count=317)
        assert [next(stream) for _ in range(317)] == original[:317]
        with self.assertRaises(SessionGap):
            next(stream)


    def test_calendar_and_reset(self):
        tmp_path = self.path
        assert not list(mnq_indicators(date(2024, 7, 4), tmp_path / "absent"))
        regular = list(replay(tmp_path / "regular.parquet"))
        short = list(replay(tmp_path / "short.parquet", date(2024, 11, 29), 210))
        assert short[0].minute.vwap is short[0].minute.ema9 is None
        assert short[0].five is short[0].fifteen is None
        assert len(short) == 210
        assert short[-1].fifteen.bar.end.time() == time(13)
        assert short[-1].fifteen.atr14 is None
        assert short[-1].five.ema21 == regular[209].five.ema21
