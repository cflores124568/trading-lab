"""
PostgreSQL / TimescaleDB connection pool + fast OHLCV query helpers.

This is now the single source of truth for all database access. It replaces the
old parquet + Python resample path with time_bucket() SQL queries that are both
faster and way more memory-efficient.
"""

from __future__ import annotations
import os
import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Generator

import numpy as np
import pandas as pd

# ── Connection pool (lazy init) ───────────────────────────────────────────────
_pool = None  # psycopg2.pool.ThreadedConnectionPool


class _TransactionConnection:
    """Let existing repository helpers share one outer commit boundary."""

    def __init__(self, connection) -> None:
        self.connection = connection
        self.after_commit: list[Callable[[], None]] = []
        self.rollback_requested = False

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def commit(self) -> None:
        # Repository-level commits are deferred to transaction().
        pass

    def rollback(self) -> None:
        # A nested reader (such as pandas) must not release transaction locks.
        self.rollback_requested = True


_transaction: ContextVar[_TransactionConnection | None] = ContextVar(
    "database_transaction", default=None
)


@contextmanager
def transaction() -> Generator:
    """Commit nested repository operations together, or roll all of them back.

    Schema initialization must happen before entering this scope: repository
    schema-ready flags describe committed DDL, not a tentative transaction.
    """
    if _transaction.get() is not None:
        raise RuntimeError("Nested database transactions are not supported.")
    with _conn() as connection:
        scope = _TransactionConnection(connection)
        token = _transaction.set(scope)
        try:
            yield scope
            if scope.rollback_requested:
                raise RuntimeError("A database operation failed inside the transaction.")
            connection.commit()
        finally:
            _transaction.reset(token)
    for publish in scope.after_commit:
        publish()


@contextmanager
def savepoint() -> Generator:
    """Recover from one operation failure while keeping the outer transaction locks."""
    scope = _transaction.get()
    if scope is None or scope.rollback_requested:
        raise RuntimeError("A savepoint requires a healthy database transaction.")

    pending_callbacks = len(scope.after_commit)
    with scope.cursor() as cursor:
        cursor.execute("SAVEPOINT nested_work")
        try:
            yield
            if scope.rollback_requested:
                raise RuntimeError("A database operation failed inside the savepoint.")
            cursor.execute("RELEASE SAVEPOINT nested_work")
        except Exception:
            cursor.execute("ROLLBACK TO SAVEPOINT nested_work")
            scope.rollback_requested = False
            del scope.after_commit[pending_callbacks:]
            cursor.execute("RELEASE SAVEPOINT nested_work")
            raise


def after_commit(publish: Callable[[], None]) -> None:
    """Publish a memory mirror only after the enclosing transaction succeeds."""
    scope = _transaction.get()
    if scope is None:
        publish()
    else:
        scope.after_commit.append(publish)


def db_configured() -> bool:
    """Tell the app whether a real DATABASE_URL is configured right now."""
    return bool(os.environ.get("DATABASE_URL"))


def _db_url() -> str:
    """Return the configured database URL or raise a helpful error."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL environment variable is not set. "
            "Add it to your .env file."
        )
    return url


def _read_sql(sql: str, params: list | None = None, parse_dates: list[str] | None = None) -> pd.DataFrame:
    """Read SQL through pandas while suppressing the unsupported-DBAPI warning.

    Pandas warns when handed a raw psycopg2 connection even though the query
    works fine for our local app. Using the URL directly introduced parameter
    binding issues with our `%s` SQL placeholders, so we keep the stable read
    path and silence just that one noisy warning.
    """
    with _conn() as conn:
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message="pandas only supports SQLAlchemy connectable",
                category=UserWarning,
            )
            return pd.read_sql(sql, conn, params=params, parse_dates=parse_dates)


def _init_pool() -> None:
    """Lazy-init the connection pool the first time we actually need the DB.

    This keeps imports fast and lets unit tests run without a real database
    (the pool only gets created on first query).
    """
    global _pool
    if _pool is not None:
        return  # already initialized

    try:
        from psycopg2 import pool as pg_pool
        from psycopg2.extensions import parse_dsn
    except ImportError as exc:
        raise ImportError(
            "psycopg2 is required for database access. "
            "Run: pip install psycopg2-binary"
        ) from exc

    # Creates 1–10 warm connections that we reuse instead of opening new ones
    # every time. ThreadedConnectionPool is safe for multi-threaded web apps.
    # Pin UTC. Under a timezone with daylight saving, pandas blanks every
    # timestamp after a clock change and date filters move by hours.
    dsn = _db_url()
    options = f"{parse_dsn(dsn).get('options', '')} -c timezone=UTC".strip()
    _pool = pg_pool.ThreadedConnectionPool(minconn=1, maxconn=10, dsn=dsn, options=options)


@contextmanager
def _conn() -> Generator:
    """Borrow a connection from the pool (creating the pool if needed) and
    always return it afterwards, even if an error occurs.
    """
    scope = _transaction.get()
    if scope is not None:
        yield scope
        return

    _init_pool()
    conn = _pool.getconn()
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        _pool.putconn(conn)


# ── Interval → time_bucket string ────────────────────────────────────────────
_BUCKET_MAP: dict[str, str] = {
    "1min": "1 minute",
    "5min": "5 minutes",
    "10min": "10 minutes",
    "15min": "15 minutes",
    "30min": "30 minutes",
    "1h": "1 hour",
    "4h": "4 hours",
    "1d": "1 day",
    "1w": "1 week",
}


def _bucket(interval: str) -> str:
    """Convert our canonical interval into a TimescaleDB time_bucket string."""
    b = _BUCKET_MAP.get(interval)
    if b is None:
        raise ValueError(
            f"Unknown interval '{interval}'. "
            f"Valid: {list(_BUCKET_MAP.keys())}"
        )
    return b


def candle_start(interval: str) -> str:
    """Return the SQL that maps a one-minute bar to the start of its candle.

    Futures trading days run from 18:00 to 17:00 New York, so a daily candle is
    labeled with the date it ends on, at midnight UTC. Weeks start on Monday's
    trading day, which opens on Sunday evening.
    """
    bucket = _bucket(interval)
    if interval in ("1d", "1w"):
        unit = "day" if interval == "1d" else "week"
        trading_day = "(ts AT TIME ZONE 'America/New_York') + INTERVAL '6 hours'"
        return f"date_trunc('{unit}', {trading_day}) AT TIME ZONE 'UTC'"
    return f"time_bucket('{bucket}', ts)"


def _inclusive_end(value):
    """A bare date includes that UTC day. Explicit instants stay exact."""
    if isinstance(value, str) and len(value) == 10 and value[4] == value[7] == "-":
        return (pd.Timestamp(value, tz="UTC") + pd.Timedelta(days=1, microseconds=-1)).isoformat()
    return value


def candle_range(interval: str, start=None, end=None, after=None) -> tuple[str, str, list]:
    """Return WHERE and HAVING conditions that pick whole candles by start time.

    A range that cut raw bars instead would shorten its last candle to a minute
    whenever the end is a candle's own start time. WHERE only narrows the scan.
    """
    start_sql, bucket = candle_start(interval), _bucket(interval)
    # Daily and weekly candles open the evening before their label.
    early = "1 day" if interval in ("1d", "1w") else "0"
    where, having, where_params, having_params = [], [], [], []
    for value, compare in ((start, ">="), (after, ">")):
        if value:
            where.append(f"ts >= %s::timestamptz - INTERVAL '{early}'")
            having.append(f"{start_sql} {compare} %s::timestamptz")
            where_params.append(value)
            having_params.append(value)
    if end:
        end = _inclusive_end(end)
        where.append(f"ts < %s::timestamptz + INTERVAL '{bucket}'")
        having.append(f"{start_sql} <= %s::timestamptz")
        where_params.append(end)
        having_params.append(end)
    return (
        "".join(f" AND {condition}" for condition in where),
        "HAVING " + " AND ".join(having) if having else "",
        where_params + having_params,
    )


# ── Public query helpers ──────────────────────────────────────────────────────
def get_ohlcv(
    symbol: str,
    interval: str = "1min",
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    """Fetch OHLCV bars for a symbol from TimescaleDB.

    For 1min it reads straight from ohlcv_1m. For everything else it
    aggregates in SQL — much faster and lighter than doing it in pandas. Dates
    pick candles by their start time, and every candle is whole.

    Returns a DataFrame with DatetimeIndex named 'ts' and columns
    [open, high, low, close, volume].
    """
    if interval == "1min":
        # Direct read — no aggregation needed
        params: list = [symbol]
        date_filter = ""
        if start_date:
            params.append(start_date)
            date_filter += " AND ts >= %s"
        if end_date:
            params.append(_inclusive_end(end_date))
            date_filter += " AND ts <= %s"
        sql = f"""
            SELECT ts, open, high, low, close, volume
            FROM ohlcv_1m
            WHERE symbol = %s
            {date_filter}
            ORDER BY ts
        """
    else:
        # Aggregate on the DB side — this is the big win
        where, having, range_params = candle_range(interval, start_date, end_date)
        params = [symbol, *range_params]
        sql = f"""
            SELECT
                {candle_start(interval)} AS ts,
                first(open, ts) AS open,
                max(high) AS high,
                min(low) AS low,
                last(close, ts) AS close,
                sum(volume) AS volume
            FROM ohlcv_1m
            WHERE symbol = %s
            {where}
            GROUP BY 1
            {having}
            ORDER BY 1
        """

    if limit:
        params.append(limit)
        sql += " LIMIT %s"

    df = _read_sql(sql, params=params, parse_dates=["ts"])

    df.set_index("ts", inplace=True)
    df.index.name = "ts"

    # Ensure float64 so NumPy and later code stay happy
    for col in ["open", "high", "low", "close", "volume"]:
        if col in df.columns:
            df[col] = df[col].astype(np.float64)

    return df


def get_next_ohlcv_bar(
    symbol: str,
    interval: str = "1min",
    *,
    after_time: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any] | None:
    """Fetch the next candle after a cursor for historical paper running.

    This is the "give me one next bar" helper so the runner can advance a
    session bar-by-bar without loading a whole window every time. It respects
    optional start/end bounds and returns one normalized dict, or `None` when
    the window is exhausted.
    """
    if interval == "1min":
        params: list[Any] = [symbol]
        filters = []
        if start_date:
            filters.append("ts >= %s")
            params.append(start_date)
        if end_date:
            filters.append("ts <= %s")
            params.append(_inclusive_end(end_date))
        if after_time:
            filters.append("ts > %s")
            params.append(after_time)

        where_tail = ""
        if filters:
            where_tail = " AND " + " AND ".join(filters)

        sql = f"""
            SELECT ts, open, high, low, close, volume
            FROM ohlcv_1m
            WHERE symbol = %s
            {where_tail}
            ORDER BY ts
            LIMIT 1
        """
        df = _read_sql(sql, params=params, parse_dates=["ts"])
    else:
        where, having, range_params = candle_range(interval, start_date, end_date, after_time)
        params = [symbol, *range_params]
        sql = f"""
            SELECT
                {candle_start(interval)} AS ts,
                first(open, ts) AS open,
                max(high) AS high,
                min(low) AS low,
                last(close, ts) AS close,
                sum(volume) AS volume
            FROM ohlcv_1m
            WHERE symbol = %s
            {where}
            GROUP BY 1
            {having}
            ORDER BY 1
            LIMIT 1
        """
        df = _read_sql(sql, params=params, parse_dates=["ts"])

    if df.empty:
        return None

    row = df.iloc[0]
    ts = row["ts"]
    return {
        "time": ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
        "open": float(row["open"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "close": float(row["close"]),
        "volume": float(row["volume"]),
    }


def list_db_symbols() -> list[dict]:
    """Return metadata for every symbol that has data in the DB.

    Joins with the symbols table for full_name / tick info and includes
    row count + date range. Returns list of dicts that match the DatasetInfo
    shape so the frontend doesn't need changes.
    """
    sql = """
        SELECT
            o.symbol,
            s.full_name,
            s.exchange,
            s.tick_size,
            s.tick_value,
            count(*) AS rows,
            min(o.ts) AS start_date,
            max(o.ts) AS end_date
        FROM ohlcv_1m o
        LEFT JOIN symbols s USING (symbol)
        GROUP BY o.symbol, s.full_name, s.exchange, s.tick_size, s.tick_value
        ORDER BY o.symbol
    """

    df = _read_sql(sql)

    results = []
    for _, row in df.iterrows():
        results.append({
            "symbol": row["symbol"],
            "full_name": row.get("full_name") or row["symbol"],
            "exchange": row.get("exchange") or "CME",
            "tick_size": float(row.get("tick_size") or 0.25),
            "tick_value": float(row.get("tick_value") or 12.50),
            "rows": int(row["rows"]),
            "start_date": row["start_date"].isoformat() if hasattr(row["start_date"], "isoformat") else str(row["start_date"]),
            "end_date": row["end_date"].isoformat() if hasattr(row["end_date"], "isoformat") else str(row["end_date"]),
        })

    return results


def get_symbol_info(symbol: str) -> dict | None:
    """Return metadata for a single symbol, or None if not found."""
    sql = """
        SELECT
            s.symbol, s.full_name, s.exchange,
            s.tick_size, s.tick_value,
            count(o.ts) AS rows,
            min(o.ts) AS start_date,
            max(o.ts) AS end_date
        FROM symbols s
        LEFT JOIN ohlcv_1m o USING (symbol)
        WHERE s.symbol = %s
        GROUP BY s.symbol, s.full_name, s.exchange, s.tick_size, s.tick_value
    """

    df = _read_sql(sql, params=[symbol.upper()])

    if df.empty:
        return None

    row = df.iloc[0]
    return {
        "symbol": row["symbol"],
        "full_name": row["full_name"],
        "exchange": row["exchange"],
        "tick_size": float(row["tick_size"]),
        "tick_value": float(row["tick_value"]),
        "rows": int(row["rows"]),
        "start_date": row["start_date"].isoformat() if hasattr(row["start_date"], "isoformat") else None,
        "end_date": row["end_date"].isoformat() if hasattr(row["end_date"], "isoformat") else None,
    }


def get_symbol_range(symbol: str) -> dict | None:
    """Return just the first and last bar time for a symbol.

    Unlike get_symbol_info this skips count(*), so it stays an index lookup on
    (symbol, ts) instead of scanning millions of rows.
    """
    sql = """
        SELECT min(ts) AS start_date, max(ts) AS end_date
        FROM ohlcv_1m
        WHERE symbol = %s
    """

    df = _read_sql(sql, params=[symbol.upper()])

    if df.empty or pd.isna(df.iloc[0]["end_date"]):
        return None

    row = df.iloc[0]
    return {
        "symbol": symbol.upper(),
        "start_date": pd.Timestamp(row["start_date"]).isoformat(),
        "end_date": pd.Timestamp(row["end_date"]).isoformat(),
    }


def health_check() -> dict:
    """Quick DB health check returns status and latest bar per symbol

    Used by the /health endpoint, which Docker polls every 15s. A per-symbol
    count(*) scans the whole table (8s+ at 11M rows) and blows the healthcheck
    timeout, so this sticks to max(ts), which is an index lookup.
    """
    try:
        sql = """
            SELECT s.symbol,
                   (SELECT max(o.ts) FROM ohlcv_1m o WHERE o.symbol = s.symbol) AS last_bar
            FROM symbols s
            ORDER BY s.symbol
        """
        df = _read_sql(sql)
        df = df.dropna(subset=["last_bar"])

        return {
            "db_status": "ok",
            "symbols": {
                row.symbol: pd.Timestamp(row.last_bar).isoformat()
                for row in df.itertuples(index=False)
            },
        }
    except Exception as exc:
        return {"db_status": "error", "detail": str(exc)}
