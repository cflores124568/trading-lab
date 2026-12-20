"""Offline MNQ indicators. Each frame uses only its own completed cash bars."""

import argparse
from dataclasses import asdict, dataclass
from datetime import date
import json
from math import isfinite
from pathlib import Path
from typing import Iterator

import numpy as np

from agent_sessions import ARCHIVE, Candle, mnq_session
from services.indicators import _atr, _ema, _rsi, _sma, _vwap


@dataclass(frozen=True)
class Indicators:
    bar: Candle
    sma9: float | None
    sma21: float | None
    ema9: float | None
    ema21: float | None
    rsi14: float | None
    atr14: float | None
    vwap: float | None


@dataclass(frozen=True)
class Snapshot:
    """Latest closed values as of minute.bar.end, including their source bars."""
    minute: Indicators
    five: Indicators | None
    fifteen: Indicators | None


def _last(values):
    value = float(values[-1])
    return value if isfinite(value) else None


class _History:
    def __init__(self):
        self.rows = []
        self.latest = None

    def update(self, bar: Candle | None) -> Indicators | None:
        if bar is None:
            return self.latest
        # At most 390 rows. Reuse batch kernels on the available prefix so a
        # later gap cannot suppress or alter any already completed snapshot.
        self.rows.append((bar.high, bar.low, bar.close, bar.volume))
        high, low, close, volume = np.asarray(self.rows, dtype=float).T
        with np.errstate(invalid="ignore"):  # VWAP before the first trade
            vwap = _last(_vwap(high, low, close, volume))
        self.latest = Indicators(
            bar, _last(_sma(close, 9)), _last(_sma(close, 21)),
            _last(_ema(close, 9)), _last(_ema(close, 21)),
            _last(_rsi(close, 14)), _last(_atr(high, low, close, 14)), vwap,
        )
        return self.latest


def mnq_indicators(day: date, path: Path = ARCHIVE) -> Iterator[Snapshot]:
    minute, five, fifteen = _History(), _History(), _History()
    for event in mnq_session(day, path):
        yield Snapshot(minute.update(event.minute), five.update(event.five),
                       fifteen.update(event.fifteen))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    latest = None
    try:
        for latest in mnq_indicators(args.date):
            pass
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(asdict(latest), default=str, allow_nan=False, indent=2)
          if latest else "Cash market closed")
