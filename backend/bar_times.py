"""What stored bar times mean. Shared by the loader, the import and the fetch script."""

import pandas as pd
import pytz

# fetch_databento.py saves bar starts as New York wall time without a timezone.
ARCHIVE_TIMEZONE = "America/New_York"


def archive_times(df: pd.DataFrame) -> pd.Series:
    """Return a Databento archive's bar times in UTC, or refuse to guess."""
    if "ts_event" not in df.columns:
        raise ValueError("Not a Databento archive: it has no ts_event column.")

    ts = df["ts_event"]
    if not pd.api.types.is_datetime64_any_dtype(ts) or ts.isna().any():
        raise ValueError("The archive's ts_event column must hold a time for every bar.")

    if ts.dt.tz is None:
        try:
            ts = ts.dt.tz_localize(ARCHIVE_TIMEZONE)
        except pytz.exceptions.InvalidTimeError as exc:
            raise ValueError(
                f"The archive has a bar in an hour the clock change skips or repeats: {exc}"
            ) from exc
    # A one-minute bar that starts mid-minute would run into the next candle.
    if (ts != ts.dt.floor("min")).any():
        raise ValueError("The archive has a bar that doesn't start on a whole minute.")
    return ts.dt.tz_convert("UTC").dt.as_unit("ns")


def stored_range(cur, symbol: str) -> tuple:
    """Return (bars, first, last) for a symbol in ohlcv_1m."""
    cur.execute("SELECT count(*), min(ts), max(ts) FROM ohlcv_1m WHERE symbol = %s", (symbol,))
    return cur.fetchone()


def times_verified(cur, symbol: str, stored: tuple) -> bool:
    """Tell whether the import has already verified this symbol.

    Assumes only the import writes to ohlcv_1m. A changed count or range cancels
    the record, but an edit that keeps both goes unnoticed. The import's --verify
    option compares every bar.
    """
    cur.execute("SELECT to_regclass('bar_time_checks')")
    if cur.fetchone()[0] is None:
        return False
    cur.execute("SELECT bars, first_ts, last_ts FROM bar_time_checks WHERE symbol = %s", (symbol,))
    return cur.fetchone() == stored
