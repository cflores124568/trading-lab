from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from agent_day import run_day, scripted_replies
from agent_decision import Decision, InvalidDecision, parse_decision
from agent_provider import Model, ProviderReply, ProviderTimeout, RateLimited
from mock_agent_provider import MOCK_MODEL, ScriptedProvider

DAY = date(2024, 1, 3)
RULES = {"name": "Test 50k", "account_size": 50_000, "daily_loss_limit": None,
         "max_drawdown": 0.04, "profit_target": 0.06, "consistency_rule": False}


def reply(action, stop=None):
    return json.dumps({"action": action, "stop": stop, "reason": "test"})


class DecisionFormatTests(unittest.TestCase):
    def test_accepts_each_action(self):
        for action in ("buy", "sell"):
            self.assertEqual(parse_decision(reply(action, 99), 0), Decision(action, "test", 99.0))
        self.assertEqual(parse_decision(reply("hold", 99), 0), Decision("hold", "test"))
        self.assertEqual(parse_decision(reply("hold", 99), 1), Decision("hold", "test", 99.0))
        self.assertEqual(parse_decision(reply("exit"), -1), Decision("exit", "test"))

    def test_rejects_unusable_replies(self):
        bad = ("", "buy", "[]", "null", "[" * 100_000, '{"action":"buy"}', reply("BUY", 9), reply(["buy"], 9),
               reply("buy"), reply("buy", "99"), reply("buy", True), reply("buy", float("nan")), reply("buy", -1),
               reply("buy", 10**400), '{"action":"buy","stop":9,"reason":" "}', '{"action":"buy","stop":9,"reason":1}',
               '{"action":"buy","stop":9,"reason":"x","size":9}', '{"action":"buy","reason":"x"}', None)
        for content in bad:
            with self.subTest(content=str(content)[:40]), self.assertRaises(InvalidDecision):
                parse_decision(content, 0)
        with self.assertRaisesRegex(InvalidDecision, "flat"):
            parse_decision(reply("exit"), 0)


class DayTests(unittest.TestCase):
    """Fixture opens at 100 and gains a point a minute, so every fill is known."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "bars.parquet"
        self.rows = []

    def run_day(self, at=(), replies=None, count=390, jump=390, day=DAY, provider=None, **options):
        bars = []
        for i in range(count):
            price = (100 + i + (500 if i >= jump else 0)) * 10**9
            bars.append(dict(ts_event=datetime.combine(day, time(9, 30)) + timedelta(minutes=i),
                             symbol="MNQ.c.0", open=price, close=price, high=price + 10**9,
                             low=price - 10**9, volume=i))
        pq.write_table(pa.Table.from_pylist(bars), self.path)
        if replies is None:
            replies = scripted_replies(at, day, options.get("every", 5))
        self.provider = provider or ScriptedProvider(replies)
        self.rows = []
        settings = {"rules": RULES, "max_requests": 80, "path": self.path, **options}
        return run_day(day, self.provider, self.rows.append, **settings)

    def decisions(self, outcome):
        return [r for r in self.rows if r["type"] == "decision" and r["outcome"] == outcome]

    def test_fills_at_next_open_with_spread_and_fees(self):
        report = self.run_day(["09:35=buy", "09:45=exit", "10:00=sell", "10:05=exit"])
        long, short = report["trades"]
        # Decided on the 104 close. Filled at the 105 open plus half the spread.
        self.assertEqual((long["entry_price"], long["exit_price"]), (105.25, 114.75))
        self.assertEqual(long["entry_time"], "2024-01-03T09:35:00-05:00")
        self.assertEqual(long["pnl"], 9.5 * 2 - 5)
        self.assertEqual((short["entry_price"], short["exit_price"]), (129.75, 135.25))
        self.assertEqual(short["pnl"], -5.5 * 2 - 5)
        self.assertEqual((report["net_pnl"], report["fees"]), (-2, 10))
        self.assertEqual((report["status"], report["requests"]), ("completed", 77))
        self.assertEqual(report["outcomes"], {"filled": 4, "hold": 73, "blocked": 0, "invalid": 0})

    def test_contracts_scale_profit_and_fees(self):
        report = self.run_day(["09:35=buy", "09:45=exit"], contracts=3)
        self.assertEqual((report["net_pnl"], report["fees"]), (3 * 14, 15))

    def test_gibberish_places_no_order(self):
        report = self.run_day(["09:35=gibberish", "09:40=exit"])
        self.assertEqual(report["outcomes"]["invalid"], 2)
        self.assertEqual((report["trades"], report["status"]), ([], "completed"))
        self.assertEqual(self.decisions("invalid")[0]["reply"], "gibberish")

    def test_risk_rules_block_trades(self):
        report = self.run_day(["09:35=buy", "09:40=buy", "09:45=sell", "09:50=exit"])
        self.assertEqual(report["outcomes"]["blocked"], 2)
        self.assertEqual(len(report["trades"]), 1)
        self.assertIn("conflict", self.decisions("blocked")[0]["detail"][0])
        for limits in ({"max_contracts": 5}, {"max_contracts": 9, "rules": {**RULES, "max_micro_contracts": 5}}):
            report = self.run_day(["09:35=buy"], contracts=6, **limits)
            self.assertEqual((report["outcomes"]["blocked"], report["trades"]), (1, []))

    def test_loss_limits_flatten_and_stop(self):
        cases = [(RULES, "drawdown"),
                 ({**RULES, "max_drawdown": 0.5, "daily_loss_limit": 0.02, "daily_loss_mode": "soft_pause"}, "daily loss")]
        for rules, name in cases:
            report = self.run_day(["09:35=sell"], jump=60, contracts=5, rules=rules)
            self.assertEqual((report["status"], report["detail"]), ("risk_limit", f"Hit the {name} limit"))
            trade, = report["trades"]
            self.assertEqual(trade["exit_time"], "2024-01-03T10:31:00-05:00")
            self.assertEqual(trade["exit_cause"], "risk_limit")
            self.assertEqual(report["requests"], 12)

    def test_open_position_closes_with_the_session(self):
        report = self.run_day(["15:55=buy"])
        trade, = report["trades"]
        self.assertEqual((trade["exit_time"], trade["exit_cause"]), ("2024-01-03T16:00:00-05:00", "session_end"))
        self.assertEqual(trade["exit_price"], 488.75)
        short = self.run_day(["12:55=buy"], day=date(2024, 11, 29), count=210)
        self.assertEqual(short["trades"][0]["exit_time"], "2024-11-29T13:00:00-05:00")

    def test_provider_failures_flatten_without_retrying(self):
        for error, status in ((ProviderTimeout("slow"), "provider_error"), (RateLimited(60), "rate_limited")):
            report = self.run_day(replies=[reply("buy", 1), error, reply("buy", 1)])
            self.assertEqual((report["status"], report["requests"]), (status, 2))
            self.assertIn(type(error).__name__, report["detail"])
            self.assertEqual(report["trades"][0]["exit_time"], "2024-01-03T09:40:00-05:00")
        report = self.run_day(replies=[ProviderTimeout("slow")])
        self.assertEqual((report["status"], report["trades"]), ("provider_error", []))

    def test_request_cap(self):
        report = self.run_day(["09:35=buy"], max_requests=3)
        self.assertEqual((report["status"], report["requests"]), ("request_cap", 3))
        self.assertEqual(report["trades"][0]["exit_time"], "2024-01-03T09:50:00-05:00")

    def test_switched_model_is_refused(self):
        class Switched:
            model = MOCK_MODEL

            def request(self, decision):
                return ProviderReply(Model("mock", "other"), reply("buy", 1))

        report = self.run_day(provider=Switched())
        self.assertEqual((report["status"], report["trades"]), ("provider_error", []))

    def test_data_gap_closes_at_last_seen_price(self):
        report = self.run_day(["09:35=buy"], count=20)
        trade, = report["trades"]
        self.assertEqual(report["status"], "data_gap")
        self.assertEqual((trade["exit_time"], trade["exit_price"]), ("2024-01-03T09:50:00-05:00", 118.75))

    def test_model_never_sees_the_future_or_the_date(self):
        self.run_day(["09:35=buy"])
        original = self.provider.requests
        self.run_day(["09:35=buy"], jump=200)
        changed = self.provider.requests
        self.assertEqual(original[:40], changed[:40])  # Decisions through 12:50.
        self.assertNotEqual(original[40], changed[40])
        first, second = (r.observation for r in original[:2])
        self.assertEqual((first.time, first.position, len(first.five_minute_bars)), ("09:35", 0, 1))
        self.assertEqual((second.position, second.entry_price), (1, 105.25))
        self.assertNotIn("2024", json.dumps([r["view"] for r in self.rows if r["type"] == "decision"]))

    def test_stop_triggers_between_questions(self):
        # The 09:38 minute is the first with a high above 108.5.
        report = self.run_day(["09:35=sell@108.5"])
        trade, = report["trades"]
        self.assertEqual((trade["exit_cause"], trade["exit_time"]), ("stop", "2024-01-03T09:39:00-05:00"))
        self.assertEqual((trade["entry_price"], trade["exit_price"]), (104.75, 108.75))
        self.assertEqual((report["stopped_out"], report["requests"]), (1, 77))
        view = self.rows[-1]["view"]
        self.assertEqual((view["position"], view["stop"]), (0, None))
        self.assertEqual((view["trades_today"][0]["exit_time"], view["trades_today"][0]["exit_cause"]), ("09:39", "stop"))

    def test_jump_past_the_stop_fills_at_the_worse_price(self):
        trade, = self.run_day(["09:35=sell@140"], jump=20)["trades"]
        self.assertEqual((trade["exit_price"], trade["exit_time"]), (620.25, "2024-01-03T09:51:00-05:00"))
        # Past the stop before the entry even fills.
        trade, = self.run_day(["09:35=sell@140"], jump=5)["trades"]
        self.assertEqual((trade["entry_price"], trade["exit_price"]), (604.75, 605.25))

    def test_stop_must_be_on_the_right_side(self):
        for order in ("09:35=buy@104", "09:35=sell@104"):
            report = self.run_day([order])
            self.assertEqual((report["outcomes"]["blocked"], report["trades"]), (1, []))
            self.assertIn("wrong side", self.decisions("blocked")[0]["detail"][0])

    def test_stop_only_moves_closer(self):
        self.run_day(["09:35=buy@90", "09:40=hold@95", "09:45=hold@92", "09:50=hold@500", "09:55=hold"])
        stops = [r["view"]["stop"] for r in self.rows if r["type"] == "decision"]
        self.assertEqual(stops[:6], [None, 90, 95, 95, 95, 95])
        self.run_day(["09:35=sell@900", "09:40=hold@800", "09:45=hold@850"])
        stops = [r["view"]["stop"] for r in self.rows if r["type"] == "decision"]
        self.assertEqual(stops[:4], [None, 900, 800, 800])

    def test_news_schedule(self):
        self.run_day(day=date(2025, 9, 17))
        views = {r["view"]["time"]: r["view"]["scheduled_news"] for r in self.rows}
        self.assertEqual([(e["time"], e["minutes_until"]) for e in views["13:45"]], [("14:00", 15), ("14:30", 45)])
        self.assertEqual(views["14:15"][0]["minutes_until"], -15)
        self.run_day(day=date(2025, 9, 11))
        self.assertEqual(self.rows[0]["view"]["scheduled_news"][0]["name"], "CPI inflation report")
        self.run_day(day=date(2025, 9, 3))
        self.assertEqual(self.rows[0]["view"]["scheduled_news"], ())
        self.run_day()  # 2024 has no calendar, which must not read as a quiet day.
        self.assertIsNone(self.rows[0]["view"]["scheduled_news"])

    def test_logs_and_cadence(self):
        report = self.run_day(["09:45=buy"], every=15)
        self.assertEqual(report["requests"], 25)
        row = self.decisions("approved")[0]
        for key in ("prompt_version", "model", "view", "reply", "reason", "latency_seconds", "cost_usd"):
            self.assertIn(key, row)
        json.dumps(self.rows, allow_nan=False)

    def test_bad_settings(self):
        for options in ({"every": 7}, {"contracts": 0}, {"max_requests": 0}, {"commission": -1}):
            with self.assertRaises(ValueError):
                self.run_day(replies=[], **options)
        with self.assertRaisesRegex(ValueError, "closed"):
            run_day(date(2024, 7, 4), ScriptedProvider([]), print, rules=RULES, max_requests=1)
        with self.assertRaisesRegex(ValueError, "No decision"):
            scripted_replies(["09:36=buy"], DAY, 5)
