from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_gym import HistoricalBar, NoBars
from agent_practice import practice


def bars(*pairs):
    return tuple(HistoricalBar(o, c, str(i), "MES.c.0") for i, (o, c) in enumerate(pairs))


class PracticeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.args = ("MES", date(2024, 1, 5), date(2024, 1, 7), Path(tmp.name))

    @patch("agent_practice.historical_bars")
    def test_daily_reset_and_continuous_drawdown(self, load):
        # Long earns 5 then drops 3. Next day's short loses 4 before exiting.
        load.side_effect = [
            bars((9, 9), (9, 10), (10, 15), (15, 12)),
            NoBars(),
            bars((101, 101), (101, 100), (100, 104), (102, 150)),
        ]
        path, report = practice(*self.args)
        self.assertEqual(json.loads(path.read_text()), report)
        self.assertEqual(report["skipped_dates"], ["2024-01-06"])
        first, last = report["sessions"]
        self.assertEqual(first["final_position"], 1)
        self.assertIsNone(first["win_rate_pct"])
        self.assertEqual(last["max_drawdown_points"], 4)
        self.assertEqual(report["total"]["max_drawdown_points"], 7)
        self.assertEqual(report["total"]["gross_points"], 0)
        self.assertEqual(report["total"]["losses"], 1)
        rows = [json.loads(line) for line in (path.parent / last["trace"]).read_text().splitlines()]
        self.assertEqual([r["action"] for r in rows], ["hold", "sell", "exit"])
        self.assertEqual(rows[-1]["realized_points"], -2)

    @patch("agent_practice.historical_bars")
    def test_repeated_runs_preserve_results(self, load):
        load.return_value = bars((9, 9), (9, 10), (10, 9), (12, 8))
        a, first = practice(*self.args)
        b, second = practice(*self.args)
        self.assertNotEqual(a, b)
        self.assertEqual(first, second)
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertEqual(first["total"]["win_rate_pct"], 100)

    @patch("agent_practice.historical_bars")
    def test_invalid_or_missing_data(self, load):
        symbol, start, end, output = self.args
        with self.assertRaises(ValueError):
            practice(symbol, end, start, output)
        load.assert_not_called()
        load.side_effect = NoBars()
        with self.assertRaisesRegex(ValueError, "No bars"):
            practice(*self.args)
        load.side_effect = [bars((1, 2), (2, 3)), ValueError("bad prices")]
        with self.assertRaisesRegex(ValueError, "bad prices"):
            practice(*self.args)
        self.assertFalse(list(output.rglob("summary.json")))
