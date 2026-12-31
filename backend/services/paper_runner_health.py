"""Process-local evidence that the paper scheduler completed a pass."""

import logging
import math
from pathlib import Path
from time import monotonic

logger = logging.getLogger(__name__)


class LoopHealth:
    """One writer and an independent exec probe in a private directory."""

    def __init__(self, directory: Path):
        self.snapshot = directory / "last-pass"
        self._next_warning = 0.0

    def _publish(self, value: str) -> None:
        # Only replace the previous snapshot once the entire write succeeded.
        pending = self.snapshot.with_suffix(".tmp")
        try:
            pending.write_text(value, encoding="ascii")
            pending.replace(self.snapshot)
        except OSError:
            now = monotonic()
            if now >= self._next_warning:
                logger.warning("Could not publish paper runner loop health.")
                self._next_warning = now + 60

    def starting(self) -> None:
        self._publish("")

    def completed(self) -> None:
        self._publish(str(monotonic()))

    def failure(self, stale_seconds: float) -> str | None:
        if not math.isfinite(stale_seconds) or stale_seconds <= 0:
            return "invalid loop timeout"
        try:
            completed = float(self.snapshot.read_text(encoding="ascii"))
        except (OSError, ValueError):
            return "loop snapshot missing or invalid"
        age = monotonic() - completed
        if not math.isfinite(completed) or completed < 0 or age < 0:
            return "invalid loop timestamp"
        if age >= stale_seconds:
            return "scheduler loop stale"
        return None
