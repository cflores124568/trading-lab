from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_indicators import Indicators
from agent_sessions import Candle, SessionGap
from market_hours import NY
from agent_structure import Bounds, _Frame, mnq_structure
from test_agent_indicators import replay

structure_replay = partial(replay, engine=mnq_structure)


def classify(high, low, close, ema=100, vwap=100):
    frame = _Frame()
    start = datetime(2024, 1, 3, 9, 30, tzinfo=NY)
    for i in range(10):
        h, l, c = (105, 95, 100) if i < 5 else (high, low, close)
        end = start + timedelta(minutes=1)
        bar = Candle(start, end, c, h, l, c, 10)
        result = frame.update(Indicators(bar, None, None, ema, None, None, None, vwap))
        start = end
    return result


class StructureTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def test_direction_requires_both_confirmations(self):
        self.assertEqual(classify(108, 98, 104).regime, "uptrend")
        self.assertEqual(classify(102, 92, 96).regime, "downtrend")
        self.assertEqual(classify(108, 98, 104, vwap=104).regime, "mixed")
        self.assertEqual(classify(102, 92, 96, ema=95).regime, "mixed")
        self.assertEqual(classify(108, 98, 104, vwap=None).regime, "warming_up")

    def test_range_boundaries(self):
        for high, low in [(105, 95), (104, 96), (105, 96)]:
            self.assertEqual(classify(high, low, 100).regime, "range")
        for high, low in [(106, 94), (106, 95), (105, 94)]:
            self.assertEqual(classify(high, low, 100).regime, "mixed")

    def test_independent_windows_and_reset(self):
        for day, count in [(date(2024, 1, 3), 390), (date(2024, 11, 29), 210)]:
            events = list(structure_replay(self.path / str(day), day, count))
            self.assertEqual(len(events), count)
            for key, stride in [("minute", 1), ("five", 5), ("fifteen", 15)]:
                last = None
                for n, event in enumerate(events, 1):
                    frame = getattr(event, key)
                    if n % stride:
                        self.assertIs(frame, last)
                        continue
                    last = frame
                    self.assertEqual(frame.indicators.bar.end, event.minute.indicators.bar.end)
                    if n < 10 * stride:
                        self.assertEqual(frame.regime, "warming_up")
                    else:
                        self.assertEqual(frame.regime, "uptrend")
                        self.assertEqual(frame.previous, Bounds(100+n-5*stride, 99+n-10*stride))
                        self.assertEqual(frame.recent, Bounds(100+n, 99+n-5*stride))

    def test_future_mutation_and_gap(self):
        baseline = list(structure_replay(self.path / "base"))
        changed = list(structure_replay(self.path / "changed", change=317))
        self.assertEqual(baseline[:317], changed[:317])
        self.assertNotEqual(baseline[317].minute.recent, changed[317].minute.recent)
        stream = structure_replay(self.path / "gap", count=317)
        self.assertEqual([next(stream) for _ in range(317)], baseline[:317])
        with self.assertRaises(SessionGap):
            next(stream)
        self.assertEqual(list(mnq_structure(date(2024, 7, 4), self.path / "absent")), [])
