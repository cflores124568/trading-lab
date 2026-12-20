"""Offline MNQ replay during New York cash hours. All event times are Eastern."""

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

import pandas_market_calendars as calendars
import pyarrow.parquet as pq

ARCHIVE = Path(__file__).parent / "data/futures_1m/MNQ_c_0.parquet"
NY = ZoneInfo("America/New_York")
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Candle:
    start: datetime
    end: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class Completion:
    """Only candles newly closed at minute.end. Missing intervals are never filled."""
    minute: Candle
    five: Candle | None
    fifteen: Candle | None


class SessionGap(ValueError):
    """The requested session cannot continue past a missing or misordered bar."""


@lru_cache(maxsize=8)
def _schedule(year):
    calendar = calendars.get_calendar("NYSE")
    schedule = calendar.schedule(date(year, 1, 1), date(year, 12, 31))
    return {
        index.date(): (row.market_open.to_pydatetime().astimezone(NY),
                       row.market_close.to_pydatetime().astimezone(NY))
        for index, row in schedule.iterrows()
    }


def _aggregate(bars):
    return Candle(bars[0].start, bars[-1].end, bars[0].open,
                  max(b.high for b in bars), min(b.low for b in bars),
                  bars[-1].close, sum(b.volume for b in bars))


def _minute(row, start):
    if row["symbol"] != "MNQ.c.0":
        raise ValueError(f"Unexpected continuous symbol at {start}")
    o, h, low, c, volume = (row[k] for k in ("open", "high", "low", "close", "volume"))
    if (any(type(x) is not int for x in (o, h, low, c, volume))
            or volume < 0 or not 0 < low <= min(o, c) <= max(o, c) <= h < 2**63 - 1):
        raise ValueError(f"Invalid MNQ OHLCV at {start}")
    return Candle(start, start + MINUTE, o / 1e9, h / 1e9, low / 1e9, c / 1e9, volume)


def mnq_session(day: date, path: Path = ARCHIVE) -> Iterator[Completion]:
    """Closed dates yield nothing. Stop at the first gap without changing prior events."""
    window = _schedule(day.year).get(day)
    if window is None:
        return
    start, end = window
    # fetch_databento stores bar starts in New York wall time without a timezone.
    table = pq.read_table(
        path, columns=["ts_event", "symbol", "open", "high", "low", "close", "volume"],
        filters=[("ts_event", ">=", start.replace(tzinfo=None)),
                 ("ts_event", "<", end.replace(tzinfo=None))],
    )
    expected = start
    pending = []
    for row in table.to_pylist():
        if row["ts_event"] != expected.replace(tzinfo=None):
            raise SessionGap(f"Expected {expected.isoformat()}, found {row['ts_event']}")
        bar = _minute(row, expected)
        pending.append(bar)
        five = _aggregate(pending[-5:]) if len(pending) % 5 == 0 else None
        fifteen = _aggregate(pending) if len(pending) == 15 else None
        yield Completion(bar, five, fifteen)
        if fifteen:
            pending.clear()
        expected = bar.end
    if expected != end:
        raise SessionGap(f"Missing bar at {expected.isoformat()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    try:
        events = list(mnq_session(args.date))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if events:
        print(events[0].minute.start.isoformat(), "to", events[-1].minute.end.isoformat())
        print("MNQ completed bars", len(events), "1m,", sum(e.five is not None for e in events),
              "5m,", sum(e.fifteen is not None for e in events), "15m")
    else:
        print("Cash market closed")
