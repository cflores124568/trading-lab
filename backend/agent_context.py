"""Daily and 30-minute MNQ context around a cash session, using only past prices.

Trading days run 18:00 to 17:00 Eastern, so candles include overnight trading.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path

import pyarrow.parquet as pq

from agent_sessions import ARCHIVE, Candle, _aggregate, _minute
from market_hours import NY

DAYS = 15
HALF_HOUR = timedelta(minutes=30)


@dataclass(frozen=True)
class ViewBar:
    end: str
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class DailyBar:
    days_ago: int  # Trading days. Zero is today so far, starting at 18:00 last evening.
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class BiggerPicture:
    previous_day_high: float | None
    previous_day_low: float | None
    previous_day_close: float | None
    overnight_high: float | None
    overnight_low: float | None
    daily_bars: tuple[DailyBar, ...]
    thirty_minute_bars: tuple[ViewBar, ...]


def _trading_day(bar: Candle) -> date:
    return (bar.start + timedelta(hours=6)).date()


def _half_hour(bar: Candle) -> datetime:
    return bar.start.replace(minute=bar.start.minute // 30 * 30)


def _since_contract_change(bars):
    """The stored series jumps to the next contract after a Friday 09:29 cutoff.

    Prices on either side belong to different contracts, so older ones are dropped.
    """
    start = 0
    for i in range(1, len(bars)):
        if (f"{bars[i - 1].start:%a %H:%M}" == "Fri 09:29"
                and bars[i].start - bars[i - 1].start > timedelta(days=1)):
            start = i
    return bars[start:]


def _view(end, bar):
    return ViewBar(f"{end:%H:%M}", bar.open, bar.high, bar.low, bar.close, bar.volume)


class Background:
    """Loads prices before the open, then grows only from minutes already replayed."""

    def __init__(self, day: date, opened: datetime, path: Path = ARCHIVE):
        rows = pq.read_table(
            path, columns=["ts_event", "symbol", "open", "high", "low", "close", "volume"],
            filters=[("ts_event", ">=", datetime.combine(day - timedelta(days=2 * DAYS), datetime.min.time())),
                     ("ts_event", "<", opened.replace(tzinfo=None))],
        ).sort_by("ts_event").to_pylist()
        bars = _since_contract_change([_minute(row, row["ts_event"].replace(tzinfo=NY)) for row in rows])
        days = {key: _aggregate(list(group)) for key, group in groupby(bars, _trading_day) if key < day}
        self._daily = [days[key] for key in sorted(days)][-DAYS:]
        overnight = [bar for bar in bars if _trading_day(bar) == day]
        self._overnight = _aggregate(overnight) if overnight else None
        self._today = self._overnight
        self._half_hours = [_view(key + HALF_HOUR, _aggregate(list(group)))
                            for key, group in groupby(overnight, _half_hour)]
        self._pending = []

    def add(self, minute: Candle):
        self._today = _aggregate([self._today, minute]) if self._today else minute
        self._pending.append(minute)
        if minute.end.minute % 30 == 0:
            self._half_hours.append(_view(minute.end, _aggregate(self._pending)))
            self._pending = []

    def view(self) -> BiggerPicture:
        last = self._daily[-1] if self._daily else None
        night = self._overnight
        candles = [*self._daily, *([self._today] if self._today else [])]
        newest = 0 if self._today else 1
        return BiggerPicture(
            last and last.high, last and last.low, last and last.close,
            night and night.high, night and night.low,
            tuple(DailyBar(len(candles) - 1 - i + newest, b.open, b.high, b.low, b.close, b.volume)
                  for i, b in enumerate(candles)),
            tuple(self._half_hours))
