import unittest
from unittest.mock import patch

from prometheus_client import generate_latest

from services import paper_runner_worker as scheduler
from services.paper_runner_metrics import PaperRunnerMetrics


class WorkerMetricsTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.metrics = PaperRunnerMetrics(clock=lambda: self.now)
        self.worker = scheduler.DurablePaperRunnerWorker(
            metrics=self.metrics, monotonic=lambda: self.now
        )

    def sample(self, name, **labels):
        return self.metrics.registry.get_sample_value("trading_lab_paper_" + name, labels)

    def test_idle_pass_resets_age_and_scrapes_do_not_refresh_it(self):
        with patch.object(scheduler, "list_runnable_paper_session_ids", return_value=[]):
            self.assertEqual(self.worker.run_once(), 0)
            self.assertEqual(self.sample("owned_sessions"), 0)
            self.now += 31
            self.assertEqual(self.sample("loop_age_seconds"), 31)
            self.now += 1
            self.assertEqual(self.sample("loop_age_seconds"), 32)
            self.worker.run_once()
            self.assertEqual(self.sample("loop_age_seconds"), 0)
            self.assertEqual(self.sample("pass_duration_seconds_count"), 2)
            self.assertEqual(self.sample("advance_attempts_total", outcome="stepped"), 0)

    def test_slow_peer_cannot_turn_a_single_exception_into_a_retry(self):
        started = self.now
        self.metrics.advance("first", "exception")
        self.now += 31
        self.metrics.advance("slow-peer", "stepped")
        self.metrics.completed(started, owned=1)

        self.assertEqual(self.sample("advance_attempts_total", outcome="exception"), 1)
        self.assertEqual(self.sample("oldest_retry_seconds"), 0)

    def test_retry_age_ends_at_the_last_exception_even_during_a_long_pass(self):
        self.metrics.advance("first", "exception")
        self.metrics.completed(self.now, owned=0)
        self.now += 2
        started = self.now
        self.metrics.advance("first", "exception")
        self.now += 31
        self.metrics.advance("second", "exception")
        self.metrics.completed(started, owned=0)
        self.assertEqual(self.sample("oldest_retry_seconds"), 2)

        self.now += 30
        self.metrics.advance("second", "exception")
        self.metrics.completed(self.now, owned=0)
        self.assertEqual(self.sample("oldest_retry_seconds"), 30)

    def test_healthy_peer_cannot_hide_repeated_exception_and_approval_clears_it(self):
        def advance(session_id, **kwargs):
            if session_id == "sensitive-id":
                if self.now < 132:
                    raise RuntimeError("sensitive-error")
                return {}, "approval_required"
            return {"runner_state": {"poll_interval_ms": 1000}}, "stepped"

        with (
            patch.object(scheduler, "list_runnable_paper_session_ids", return_value=["sensitive-id", "peer"]),
            patch.object(scheduler, "acquire_runner_lease", return_value={"lease_token": "secret-token"}),
            patch.object(scheduler, "heartbeat_runner_lease", return_value={}),
            patch.object(scheduler, "release_runner_lease"),
            patch.object(scheduler, "advance_historical_runner_worker_once", side_effect=advance),
            self.assertLogs(scheduler.logger, level="ERROR"),
        ):
            self.assertEqual(self.worker.run_once(), 1)
            self.now += 31
            self.assertEqual(self.worker.run_once(), 1)
            self.assertEqual(self.sample("oldest_retry_seconds"), 31)
            self.assertEqual(self.sample("owned_sessions"), 1)
            self.assertEqual(self.sample("advance_attempts_total", outcome="exception"), 2)
            self.assertEqual(self.sample("advance_attempts_total", outcome="stepped"), 2)
            self.assertEqual(self.sample("loop_age_seconds"), 0)
            self.now += 1
            self.worker.run_once()
            self.assertEqual(self.sample("oldest_retry_seconds"), 0)
            self.assertEqual(self.sample("advance_attempts_total", outcome="approval_required"), 1)

        self.metrics.advance("sensitive-id", "sensitive-unexpected-outcome")
        output = generate_latest(self.metrics.registry)
        self.assertNotIn(b"sensitive", output)
        self.assertNotIn(b"secret-token", output)
        self.assertEqual(self.sample("advance_attempts_total", outcome="other"), 1)

    def test_long_poll_is_not_a_retry_and_pause_releases_ownership(self):
        with (
            patch.object(scheduler, "list_runnable_paper_session_ids", side_effect=[["one"], ["one"], []]),
            patch.object(scheduler, "acquire_runner_lease", return_value={"lease_token": "token"}),
            patch.object(scheduler, "heartbeat_runner_lease", return_value={}),
            patch.object(scheduler, "release_runner_lease"),
            patch.object(scheduler, "advance_historical_runner_worker_once",
                         return_value=({"runner_state": {"poll_interval_ms": 60000}}, "stepped")) as step,
        ):
            self.worker.run_once()
            self.now += 31
            self.assertEqual(self.worker.run_once(), 0)
            self.assertEqual(self.sample("oldest_retry_seconds"), 0)
            self.assertEqual(self.sample("owned_sessions"), 1)
            self.worker.run_once()
            self.assertEqual(self.sample("owned_sessions"), 0)
            step.assert_called_once()
