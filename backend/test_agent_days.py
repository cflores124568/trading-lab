from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import agent_days
from agent_day import PRESETS
from agent_provider import DecisionRequest, ProviderTimeout, RateLimited
from mock_agent_provider import ScriptedProvider

DAYS = [date(2025, 6, d) for d in (4, 2, 3)]
OPTIONS = {"rules": PRESETS["mff_rapid_50k"], "contracts": 1, "commission": 5.0}
HOLD = json.dumps({"action": "hold", "stop": None, "reason": "test"})


def fake_day(day, provider, record, **options):
    """Ask once per day and report just what the batch needs."""
    status, detail = "completed", None
    try:
        provider.request(DecisionRequest(SimpleNamespace(position=0, fifteen=None), "day-v1"))
    except RateLimited as exc:
        status, detail = "rate_limited", str(exc)
    except ProviderTimeout as exc:
        status, detail = "provider_error", str(exc)
    record({"day": day.isoformat()})
    return {"date": day.isoformat(), "status": status, "detail": detail, "requests": 1,
            "net_pnl": 10.0, "trades": [], "fees": 0, "outcomes": {"invalid": 0}}


@patch("agent_days.run_day", side_effect=fake_day)
class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.said = []

    def go(self, count, *outcomes):
        provider = ScriptedProvider(outcomes)
        agent_days.run_days(self.folder, DAYS, count, lambda: provider, OPTIONS, self.said.append)
        return list(agent_days.finished(self.folder))

    def test_continues_without_repeating_days(self, run):
        self.assertEqual(self.go(1, HOLD), ["2025-06-04"])
        self.assertEqual(self.go(5, HOLD, HOLD), ["2025-06-02", "2025-06-03", "2025-06-04"])
        self.assertEqual(self.go(5), ["2025-06-02", "2025-06-03", "2025-06-04"])
        self.assertEqual(run.call_count, 3)

    def test_usage_limit_stops_and_restarts_that_day(self, run):
        self.assertEqual(self.go(3, HOLD, RateLimited()), ["2025-06-04"])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(len(list(self.folder.glob("unfinished-2025-06-02-*"))), 1)
        self.assertEqual(self.go(1, HOLD), ["2025-06-02", "2025-06-04"])

    def test_two_failures_in_a_row_stop(self, run):
        self.assertEqual(self.go(3, ProviderTimeout("a"), ProviderTimeout("b"), HOLD), [])
        self.assertEqual(self.go(3, ProviderTimeout("a"), HOLD, HOLD), ["2025-06-02", "2025-06-03"])

    @patch("agent_days.day_move", side_effect=lambda day, path: {2: 5, 3: 0, 4: -5}[day.day])
    def test_picks_up_or_down_days_in_order(self, move, run):
        self.assertEqual([d.day for d in agent_days.only(DAYS, "down")], [4, 3])
        self.assertEqual([d.day for d in agent_days.only(DAYS, "up")], [2])

    def test_settings_cannot_change_midway(self, run):
        agent_days.open_run(self.folder, {"model": "a"})
        agent_days.open_run(self.folder, {"model": "a"})
        with self.assertRaisesRegex(ValueError, "different settings"):
            agent_days.open_run(self.folder, {"model": "b"})

    @patch("agent_days.day_move", side_effect=lambda day, path: -1 if day.day == 4 else 1)
    def test_comparison_uses_the_same_days(self, move, run):
        results = {d.isoformat(): fake_day(d, ScriptedProvider([HOLD]), lambda r: None) for d in DAYS}
        table = agent_days.compare(results, OPTIONS)
        self.assertEqual(set(table), {"claude", "trend", "buy_and_hold", "sell_and_hold"})
        for row in table.values():
            self.assertEqual((row["days"], row["net_pnl"], row["winning_days"]), (3, 30, 3))
            self.assertEqual((row["up_days"], row["up_days_net"], row["down_days"], row["down_days_net"]), (2, 20, 1, 10))
        self.assertEqual({c.args[0] for c in run.call_args_list}, set(DAYS))
