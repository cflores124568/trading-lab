"""Worker-local Prometheus signals. Session IDs never leave this process."""

from time import monotonic
from typing import Callable

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

_PREFIX = "trading_lab_paper_"
_OUTCOMES = frozenset({
    "stepped", "approval_required", "window_exhausted", "not_running",
    "guardrail_breached", "failed", "exception",
})


class PaperRunnerMetrics:
    def __init__(self, clock: Callable[[], float] = monotonic):
        self.registry = CollectorRegistry()
        self._clock = clock
        self._last_pass = clock()
        self._previous_errors: dict[str, float] = {}
        self._errors: dict[str, float] = {}
        self._longest_retry = 0.0

        def gauge(name, help_text):
            return Gauge(_PREFIX + name, help_text, registry=self.registry)

        gauge("loop_age_seconds", "Time since last completed pass or worker startup.").set_function(
            lambda: self._clock() - self._last_pass
        )
        self._owned = gauge("owned_sessions", "Leases held at the last completed pass.")
        self._retry_age = gauge(
            "oldest_retry_seconds",
            "Longest elapsed time between first and latest exceptions on consecutive passes for one session.",
        )
        self._duration = Histogram(
            _PREFIX + "pass_duration_seconds", "Elapsed scheduler time excluding idle sleep.",
            buckets=(.01, .05, .1, .25, .5, 1, 2, 5, 10, 15, 20, 30, 60),
            registry=self.registry,
        )
        self._advances = Counter(
            _PREFIX + "advance_attempts_total", "Due advance attempts by outcome.",
            ["outcome"], registry=self.registry,
        )
        for outcome in sorted(_OUTCOMES):
            self._advances.labels(outcome)

    def advance(self, session_id: str, outcome: str) -> None:
        self._advances.labels(outcome if outcome in _OUTCOMES else "other").inc()
        if outcome == "exception":
            # Later work on other sessions must not extend this retry streak.
            now = self._clock()
            first = self._previous_errors.get(session_id, now)
            self._errors[session_id] = first
            self._longest_retry = max(self._longest_retry, now - first)

    def completed(self, started: float, owned: int) -> None:
        now = self._clock()
        self._last_pass = now
        self._duration.observe(now - started)
        self._owned.set(owned)
        self._retry_age.set(self._longest_retry)
        self._longest_retry = 0.0
        # Forget sessions that succeeded, paused, or moved to another worker.
        self._previous_errors, self._errors = self._errors, {}
