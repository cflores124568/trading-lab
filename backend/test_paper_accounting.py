"""Paper observations keep their market clock."""
import unittest
from unittest.mock import patch

from services import paper_runner_service as runner
from services import paper_session_service as paper
from services import prop_firm_eval

START = "2024-01-10T14:30:00+00:00"
NEXT = "2024-01-10T14:31:00+00:00"


class PaperAccountingTests(unittest.TestCase):
    def setUp(self):
        self.session = {
            "paper_session_id": "test", "candidate_id": "test", "status": "running",
            "symbol": "ES", "tick_size": .25, "tick_value": 50, "commission": 5,
            "equity_curve": [100000],
            "prop_firm_rules": dict(name="test", account_size=100000, max_drawdown=.04,
                                    daily_loss_limit=None, consistency_rule=False, evaluation_model="mffu_eod"),
        }
        for name, value in (("_require_paper_session", self.session), ("_save_paper_session_any", None),
                            ("_append_paper_event_any", None)):
            p = patch.object(paper, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def action(self, action, price, when=START, **kwargs):
        return paper.execute_paper_session_action("test", action=action, price=price, filled_at=when,
                                                  sync_candidate=False, **kwargs)

    def test_intrabar_breach_survives_recovery_and_window_close(self):
        self.action("lift_ask", 200)
        paper.advance_paper_session_bar("test", dict(time=NEXT, open=100, high=100, low=100, close=100))
        self.assertTrue(runner._runner_guardrail_breached(self.session))
        paper._force_close_open_position("test", price=200, filled_at=NEXT, sync_candidate=False)
        self.assertEqual(self.session["equity_curve"], [100000, 94995, 99995])
        observations = self.session["equity_observations"]
        self.assertEqual([o["basis"] for o in observations], ["initial", "marked", "realized"])
        self.assertEqual([o["time"] for o in observations], [START, NEXT, NEXT])
        self.assertTrue(runner._runner_guardrail_breached(self.session))
        details = self.session["guardrail_state"]["details"]
        self.assertFalse(details["drawdown_evidence_incomplete"])
        self.assertEqual(details["drawdown_breach_time"], NEXT)

    def test_first_loss_and_equal_time_recovery_do_not_cancel_daily_breach(self):
        self.session["prop_firm_rules"].update(daily_loss_limit=.02, max_drawdown=.10)
        self.action("lift_ask", 200)
        self.action("mark", 140)
        self.action("flatten", 200)
        self.assertTrue(self.session["guardrail_state"]["daily_loss_breached"])
        self.assertFalse(self.session["guardrail_state"]["drawdown_breached"])
        # Equal clock readings are legitimate for ordered paper events only.
        report = prop_firm_eval.evaluate_prop_firm(self.session["prop_firm_rules"], [],
                                                  [100000, 97000], 100000, [START, START])
        self.assertTrue(report["details"]["drawdown_evidence_incomplete"])

    def test_untimed_legacy_curve_cannot_acquire_a_fictional_clock(self):
        self.session["equity_curve"] = [100000, 95000]
        self.action("lift_ask", 200)
        self.action("mark", 210, NEXT)
        state = self.session["guardrail_state"]
        self.assertTrue(state["details"]["drawdown_evidence_incomplete"])
        self.assertFalse(state["passed"])
        self.assertEqual(self.session["equity_curve"][:2], [100000, 95000])

    def test_last_mark_before_rollover_moves_trailing_floor(self):
        self.action("lift_ask", 200)
        self.action("mark", 240, "2024-01-10T22:59:00Z")
        self.action("mark", 150, "2024-01-10T23:00:00Z")
        details = self.session["guardrail_state"]["details"]
        self.assertEqual(details["drawdown_floor"], 97995)
        self.assertEqual(details["drawdown_breach_equity"], 97495)

    def test_backward_or_mismatched_history_is_incomplete(self):
        self.action("lift_ask", 200)
        self.action("mark", 200, NEXT)
        self.action("mark", 200, START)
        self.assertTrue(self.session["guardrail_state"]["details"]["drawdown_evidence_incomplete"])
        self.session["equity_observations"][-1].update(time=NEXT, equity=99000)
        self.assertTrue(paper._build_guardrail_state(self.session)["details"]["drawdown_evidence_incomplete"])
