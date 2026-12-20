from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from agent_gym import historical_bars, momentum, replay


class HistoricalReplayTests(unittest.TestCase):
    def episode(self, last, minutes=(-1, 0, 1, 2, 1440)):
        day = datetime(2024, 1, 3)
        with TemporaryDirectory() as tmp:
            prices = [100, 101, 102, last, 104]
            table = pa.table({
                "ts_event": [day + timedelta(minutes=i) for i in minutes],
                "symbol": ["MES.c.0"] * 5,
                "open": [p * 10**9 for p in prices],
                "close": [p * 10**9 + 250_000_000 for p in prices],
            })
            pq.write_table(table, Path(tmp) / "MES_c_0.parquet")
            return list(replay(historical_bars("MES", date(2024, 1, 3), Path(tmp)), momentum))

    def test_future_prices_only_change_execution(self):
        original, changed = self.episode(103), self.episode(90)
        self.assertEqual(len(original), 2)
        self.assertEqual(original[1].observation.history[-1].close, 102.25)
        self.assertEqual(original[1].action, "buy")
        self.assertNotEqual(original[1].next_open, changed[1].next_open)
        for before, after in zip(original, changed):
            self.assertEqual(before.observation, after.observation)
            self.assertEqual(before.action, after.action)

    def test_invalid_order(self):
        for minute in (0, 1):
            with self.assertRaisesRegex(ValueError, "strictly increasing"):
                self.episode(103, (-1, 0, 1, minute, 1440))
