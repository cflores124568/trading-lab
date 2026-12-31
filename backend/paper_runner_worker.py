"""Process entrypoint for durable historical paper-runner execution."""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from services.db import _conn
from services.paper_runner_health import LoopHealth


def _healthcheck(health: LoopHealth | None) -> int:
    failures = []
    try:
        with _conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                if cur.fetchone() != (1,):
                    failures.append("unexpected database response")
    except Exception:
        # The probe output is visible in container diagnostics.
        failures.append("database check failed")

    if health is not None:
        try:
            stale_seconds = float(os.environ.get("PAPER_RUNNER_STALE_SECONDS", "30"))
        except ValueError:
            failures.append("invalid loop timeout")
        else:
            reason = health.failure(stale_seconds)
            if reason:
                failures.append(reason)

    for failure in failures:
        print(f"Paper runner: {failure}", file=sys.stderr)
    return 1 if failures else 0


def main() -> int:
    load_dotenv()
    directory = os.environ.get("PAPER_RUNNER_HEALTH_DIR")
    health = LoopHealth(Path(directory)) if directory else None
    if "--healthcheck" in sys.argv[1:]:
        return _healthcheck(health)

    if health:
        health.starting()
    from services.paper_runner_worker import DurablePaperRunnerWorker

    metrics = None
    address = os.environ.get("PAPER_RUNNER_METRICS_ADDR")
    if address:
        from prometheus_client import start_http_server
        from services.paper_runner_metrics import PaperRunnerMetrics

        metrics = PaperRunnerMetrics()
        start_http_server(9808, addr=address, registry=metrics.registry)

    worker = DurablePaperRunnerWorker(metrics=metrics)
    worker.run_forever(on_pass=health.completed if health else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
