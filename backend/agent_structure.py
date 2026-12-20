"""Offline MNQ rolling market structure, available at each cash minute close."""

import argparse
from collections import deque
from dataclasses import asdict, dataclass
from datetime import date
import json
from pathlib import Path
from typing import Iterator, Literal

from agent_indicators import Indicators, mnq_indicators
from agent_sessions import ARCHIVE, Candle

WINDOW = 5
Regime = Literal["warming_up", "uptrend", "downtrend", "range", "mixed"]


@dataclass(frozen=True)
class Bounds:
    high: float
    low: float


@dataclass(frozen=True)
class Structure:
    indicators: Indicators
    regime: Regime
    reason: str
    previous: Bounds | None = None
    recent: Bounds | None = None


@dataclass(frozen=True)
class StructureSnapshot:
    minute: Structure
    five: Structure | None
    fifteen: Structure | None


def _bounds(bars: list[Candle]) -> Bounds:
    return Bounds(max(b.high for b in bars), min(b.low for b in bars))


class _Frame:
    def __init__(self):
        self.bars = deque(maxlen=2 * WINDOW)
        self.latest = None

    def update(self, values: Indicators | None) -> Structure | None:
        if values is None or (self.bars and values.bar.end == self.bars[-1].end):
            return self.latest
        self.bars.append(values.bar)
        self.latest = self._classify(values)
        return self.latest

    def _classify(self, values: Indicators) -> Structure:
        if len(self.bars) < 2 * WINDOW:
            return Structure(values, "warming_up", "insufficient_bars")
        bars = list(self.bars)
        previous = _bounds(bars[:WINDOW])
        recent = _bounds(bars[WINDOW:])
        close = values.bar.close
        if values.ema9 is None or values.vwap is None:
            regime, reason = "warming_up", "missing_ema_or_vwap"
        elif recent.high > previous.high and recent.low > previous.low:
            if close > max(values.ema9, values.vwap):
                regime, reason = "uptrend", "higher_high_and_low_confirmed"
            else:
                regime, reason = "mixed", "higher_high_and_low_unconfirmed"
        elif recent.high < previous.high and recent.low < previous.low:
            if close < min(values.ema9, values.vwap):
                regime, reason = "downtrend", "lower_high_and_low_confirmed"
            else:
                regime, reason = "mixed", "lower_high_and_low_unconfirmed"
        elif recent.high <= previous.high and recent.low >= previous.low:
            regime, reason = "range", "contained_in_previous_range"
        else:
            regime, reason = "mixed", "expanding_or_one_sided_range"
        return Structure(values, regime, reason, previous, recent)


def mnq_structure(day: date, path: Path = ARCHIVE) -> Iterator[StructureSnapshot]:
    """Yield immutable snapshots. Higher frames retain their own close timestamps."""
    minute, five, fifteen = _Frame(), _Frame(), _Frame()
    for event in mnq_indicators(day, path):
        yield StructureSnapshot(minute.update(event.minute), five.update(event.five),
                                fifteen.update(event.fifteen))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    latest = None
    try:
        for latest in mnq_structure(args.date):
            pass
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(asdict(latest), default=str, allow_nan=False, indent=2)
          if latest else "Cash market closed")
