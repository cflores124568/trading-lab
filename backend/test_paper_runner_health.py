"""Paper runner probe checks, including an opt-in real process freeze."""

import io
import os
import signal
import subprocess
import sys
import time
import unittest
import uuid
from contextlib import closing, redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import paper_runner_worker as cli
from services import paper_runner_worker as scheduler
from services.paper_runner_health import LoopHealth


class LoopHealthTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.health = LoopHealth(self.root)
        self.clock = self.enterContext(patch("services.paper_runner_health.monotonic"))
        self.clock.return_value = 100.0

    def test_idle_pass_is_fresh_until_threshold_and_restart_invalidates_it(self):
        self.assertIsNotNone(self.health.failure(30))
        worker = scheduler.DurablePaperRunnerWorker()
        with patch.object(scheduler, "list_runnable_paper_session_ids", return_value=[]), \
                patch.object(scheduler, "sleep", side_effect=InterruptedError), \
                self.assertRaises(InterruptedError):
            worker.run_forever(on_pass=self.health.completed)
        self.clock.return_value = 129.999
        self.assertIsNone(self.health.failure(30))
        self.health.starting()
        self.assertIsNotNone(self.health.failure(30))

    def test_peer_pass_cannot_mask_stalled_worker(self):
        peer = self.root / "peer"
        peer.mkdir()
        other = LoopHealth(peer)
        self.health.completed()
        self.clock.return_value = 130.0
        other.completed()
        self.assertIsNone(other.failure(30))
        self.assertEqual(self.health.failure(30), "scheduler loop stale")

    def test_only_returned_passes_publish(self):
        worker = scheduler.DurablePaperRunnerWorker()
        with patch.object(worker, "run_once", side_effect=[1, RuntimeError("failed")]), \
                patch.object(scheduler, "sleep"), \
                patch.object(worker, "close") as close, \
                patch.object(self.health, "completed", wraps=self.health.completed) as publish, \
                self.assertRaisesRegex(RuntimeError, "failed"):
            worker.run_forever(on_pass=publish)
        publish.assert_called_once_with()
        close.assert_called_once()
        self.assertIsNone(self.health.failure(30))

    def test_caught_session_error_releases_lease_but_loop_is_alive(self):
        worker = scheduler.DurablePaperRunnerWorker(owner_id="worker-a")
        with (
            patch.object(scheduler, "list_runnable_paper_session_ids", return_value=["session"]),
            patch.object(scheduler, "acquire_runner_lease", return_value={"lease_token": "token"}),
            patch.object(scheduler, "heartbeat_runner_lease", return_value={}),
            patch.object(scheduler, "advance_historical_runner_worker_once", side_effect=RuntimeError),
            patch.object(scheduler, "release_runner_lease") as release,
            patch.object(scheduler, "sleep", side_effect=InterruptedError),
            self.assertLogs(scheduler.logger, level="ERROR"),
            self.assertRaises(InterruptedError),
        ):
            worker.run_forever(on_pass=self.health.completed)
        release.assert_called_once_with("session", owner_id="worker-a", lease_token="token")
        self.assertIsNone(self.health.failure(30))

    def test_bad_timestamps_fail_closed(self):
        for value in (b"", b"oops", b"nan", b"inf", b"-1", b"100.01", b"\xff"):
            with self.subTest(value=value):
                self.health.snapshot.write_bytes(value)
                self.assertIsNotNone(self.health.failure(30))

    def test_failed_replace_preserves_previous_stamp_and_bounds_warnings(self):
        self.health.completed()
        self.clock.return_value = 130
        with patch.object(Path, "replace", side_effect=OSError), \
                self.assertLogs("services.paper_runner_health", level="WARNING") as logs:
            self.health.completed()
            self.health.completed()
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(self.health.failure(30), "scheduler loop stale")
        self.health.completed()
        self.assertIsNone(self.health.failure(30))

    def test_probe_reports_each_failure_without_leaking_db_details(self):
        stderr = io.StringIO()
        with patch.object(cli, "_conn", side_effect=RuntimeError("private")), \
                patch.dict(os.environ, PAPER_RUNNER_STALE_SECONDS="30"), redirect_stderr(stderr):
            self.health.completed()
            self.assertEqual(cli._healthcheck(self.health), 1)
            self.assertEqual(stderr.getvalue(), "Paper runner: database check failed\n")
            self.clock.return_value += 30
            self.assertEqual(cli._healthcheck(self.health), 1)
        self.assertIn("scheduler loop stale", stderr.getvalue())
        self.assertNotIn("private", stderr.getvalue())

    def test_unconfigured_probe_remains_db_only_and_invalid_timeouts_fail(self):
        with patch.object(cli, "_conn") as conn, redirect_stderr(io.StringIO()):
            cursor = conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = (1,)
            self.assertEqual(cli._healthcheck(None), 0)
            cursor.execute.assert_called_once_with("SELECT 1")
            self.health.completed()
            for value in ("nan", "inf", "0", "-1", "invalid"):
                with patch.dict(os.environ, PAPER_RUNNER_STALE_SECONDS=value):
                    self.assertEqual(cli._healthcheck(self.health), 1)


@unittest.skipUnless(os.name == "posix" and os.environ.get("PAPER_FENCING_TEST_DSN"),
                     "requires POSIX and isolated PAPER_FENCING_TEST_DSN")
class ProcessProbeTests(unittest.TestCase):
    def test_idle_frozen_and_resumed_with_postgres_reachable(self):
        import psycopg2
        from psycopg2.extensions import make_dsn

        schema = "probe_" + uuid.uuid4().hex
        dsn = os.environ["PAPER_FENCING_TEST_DSN"]
        with closing(psycopg2.connect(dsn)) as conn, conn, conn.cursor() as cursor:
            cursor.execute(f"CREATE SCHEMA {schema}")

        with TemporaryDirectory() as directory:
            env = dict(os.environ,
                       DATABASE_URL=make_dsn(dsn, options=f"-csearch_path={schema}"),
                       PAPER_RUNNER_METRICS_ADDR="",
                       PAPER_RUNNER_HEALTH_DIR=directory, PAPER_RUNNER_STALE_SECONDS="5")
            command = [sys.executable, cli.__file__]
            snapshot = LoopHealth(Path(directory)).snapshot

            def probe(**overrides):
                return subprocess.run(
                    [*command, "--healthcheck"], env={**env, **overrides},
                    capture_output=True, text=True, timeout=10,
                )

            def wait_for_pass(previous):
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    self.assertIsNone(worker.poll(), "scheduler exited")
                    if snapshot.exists() and snapshot.read_text() not in ("", previous):
                        return
                    time.sleep(0.05)
                self.fail("scheduler failed to complete a pass")

            with subprocess.Popen(command, env=env) as worker:
                try:
                    wait_for_pass("")
                    self.assertEqual(probe().returncode, 0)
                    worker.send_signal(signal.SIGSTOP)
                    time.sleep(5.25)
                    frozen = snapshot.read_text()
                    self.assertEqual(probe(PAPER_RUNNER_HEALTH_DIR="").returncode, 0)
                    stalled = probe()
                    self.assertEqual(stalled.returncode, 1)
                    self.assertEqual(stalled.stderr.strip(), "Paper runner: scheduler loop stale")
                    worker.send_signal(signal.SIGCONT)
                    wait_for_pass(frozen)
                    self.assertEqual(probe().returncode, 0)
                finally:
                    worker.kill()
