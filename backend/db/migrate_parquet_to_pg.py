#!/usr/bin/env python3
"""
migrate_parquet_to_pg.py

One-time script to migrate all Databento 1-minute parquet files into my new
ohlcv_1m TimescaleDB hypertable.

Uses COPY (via psycopg2 copy_expert) so it’s fast even with 11M+ rows.
All symbols are saved together, so a failure leaves the database as it was.

Before adding bars it checks that the ones already stored happened when the
archive says they did. Bars it can't account for are never added to or deleted.

Run with --dry-run first to see what it would do without writing anything.
--verify also writes nothing and compares every stored bar, even ones an earlier
import verified.
--replace reloads a symbol from the archive, for example to fill gaps. It runs only
if every stored bar would keep its time and values, so it never moves shifted bars.
See docs/SESSION_STRATEGIES.md#stored-bar-times.
"""

import argparse
import io
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bar_times import ARCHIVE_TIMEZONE, archive_times, stored_range, times_verified

load_dotenv()

# onfig 
PARQUET_DIR = Path(__file__).resolve().parent.parent / "data" / "futures_1m"

# Symbol key -> clean symbol name (mirrors data_loader.py)
SYMBOL_MAP: dict[str, str] = {
    "NQ_c_0": "NQ",
    "MNQ_c_0": "MNQ",
    "ES_c_0": "ES",
    "MES_c_0": "MES",
    "GC_c_0": "GC",
    "MGC_c_0": "MGC",
}

# Databento stores prices as fixed-point int64 scaled by 1e9
PRICE_SCALE = 1e9

VALUE_COLUMNS = ["open", "high", "low", "close", "volume"]

# One cash session. Fewer matching bars are too weak a sign to report a shift.
MIN_SHIFTED_BARS = 390


#  Helpers 
def get_connection():
    """Return a psycopg2 connection using DATABASE_URL from .env."""
    try:
        import psycopg2
    except ImportError:
        print("ERROR: psycopg2 not installed. Run: pip install psycopg2-binary")
        sys.exit(1)

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("ERROR: DATABASE_URL environment variable not set.")
        print("Add it to your .env file like:")
        print("DATABASE_URL=postgresql://user:pass@localhost:5432/trading_lab")
        sys.exit(1)

    return psycopg2.connect(url)


def load_parquet(path: Path, symbol: str) -> pd.DataFrame:
    """Load a Databento parquet file and clean it up for TimescaleDB insertion.

    Converts ts_event/date to proper datetime, scales fixed-point prices to float64,
    adds the symbol column, drops any rows with null OHLCV, and keeps only the
    columns the table actually needs.
    """
    df = pd.read_parquet(path)

    df["ts"] = archive_times(df)

    # Scale prices from fixed-point int64 to real dollars
    price_cols = ["open", "high", "low", "close"]
    for col in price_cols:
        if col in df.columns:
            if df[col].max() > 1e8:  # still in fixed-point
                df[col] = df[col] / PRICE_SCALE
            df[col] = df[col].astype(np.float64)

    if "volume" in df.columns:
        df["volume"] = df["volume"].astype(np.float64)

    df["symbol"] = symbol

    # Keep only columns the table expects
    keep = ["ts", "symbol", "open", "high", "low", "close", "volume"]
    df = df[[c for c in keep if c in df.columns]].copy()

    df.dropna(subset=["open", "high", "low", "close", "volume"], inplace=True)
    df.drop_duplicates(subset=["ts"], keep="last", inplace=True)
    df.sort_values("ts", inplace=True)
    df.reset_index(drop=True, inplace=True)

    return df


@dataclass(frozen=True)
class StoredBars:
    """What the archive can prove about a symbol's stored bars."""

    state: str  # empty, utc, gaps, shifted, mixed or unknown
    evidence: str
    replaceable: bool  # reloading keeps every stored bar at the same time and values


def read_stored_bars(cur, symbol: str) -> pd.DataFrame:
    """Read a symbol's bars, indexed by UTC time. COPY keeps millions of rows cheap."""
    buf = io.BytesIO()
    query = cur.mogrify(
        "COPY (SELECT (extract(epoch FROM ts) * 1000000)::bigint AS ts, open, high, low, close, volume"
        " FROM ohlcv_1m WHERE symbol = %s) TO STDOUT WITH (FORMAT csv, HEADER)",
        (symbol,),
    )
    cur.copy_expert(query.decode(), buf)
    buf.seek(0)
    stored = pd.read_csv(buf, float_precision="round_trip")
    stored["ts"] = pd.to_datetime(stored["ts"], unit="us", utc=True).dt.as_unit("ns")
    return stored.set_index("ts")


def check_stored_bars(stored: pd.DataFrame, archive: pd.DataFrame) -> StoredBars:
    """Compare every stored bar with the archive under two readings of its time.

    Earlier versions of this script wrote New York times without an offset, so
    the database timezone of the day decided what they became. Usually that was
    UTC, which left bars four or five hours early. Anything else is unknown.
    """
    if stored.empty:
        return StoredBars("empty", "no stored bars", True)

    archive = archive.set_index("ts")[VALUE_COLUMNS]
    values = stored[VALUE_COLUMNS].to_numpy()
    as_utc = stored.index
    # Correct UTC times can land in a skipped or repeated New York hour.
    as_new_york = (
        as_utc.tz_localize(None)
        .tz_localize(ARCHIVE_TIMEZONE, ambiguous="NaT", nonexistent="NaT")
        .tz_convert("UTC")
    )
    utc = (archive.reindex(as_utc).to_numpy() == values).all(axis=1)
    shifted = (archive.reindex(as_new_york).to_numpy() == values).all(axis=1)
    in_range = (archive.index >= as_utc.min()) & (archive.index <= as_utc.max())
    missing = int(in_range.sum() - as_utc.isin(archive.index).sum())

    if utc.all() and not shifted.all():
        state = "gaps" if missing else "utc"
    elif shifted.all() and not utc.all() and len(stored) >= MIN_SHIFTED_BARS:
        state = "shifted"
    elif (utc | shifted).all() and not utc.all() and not shifted.all():
        state = "mixed"
    else:
        state = "unknown"

    evidence = (
        f"{len(stored):,} stored bars: {int(utc.sum()):,} match the archive at the right time, "
        f"{int(shifted.sum()):,} match 4-5 hours early, {int((~(utc | shifted)).sum()):,} match neither, "
        f"{missing:,} archive bars missing in between"
    )
    # "shifted" is a diagnosis, not proof. A correct bar can hide among shifted ones
    # when a later bar has the same values, so bars are never moved automatically.
    return StoredBars(state, evidence, state in ("utc", "gaps"))


def record_verified(cur, symbol: str) -> None:
    """Remember that every stored bar for this symbol has a correct UTC time."""
    cur.execute(
        """
        INSERT INTO bar_time_checks (symbol, bars, first_ts, last_ts)
        SELECT symbol, count(*), min(ts), max(ts) FROM ohlcv_1m WHERE symbol = %s GROUP BY symbol
        ON CONFLICT (symbol) DO UPDATE SET
            bars = EXCLUDED.bars, first_ts = EXCLUDED.first_ts,
            last_ts = EXCLUDED.last_ts, checked_at = now()
        """,
        (symbol,),
    )


def copy_to_db(conn, df: pd.DataFrame, symbol: str, replace: bool) -> int:
    """Bulk COPY a DataFrame into a temp table, then merge into ohlcv_1m.

    If replace=True, deletes existing rows for this symbol first.
    Otherwise, rows are merged with ON CONFLICT so reruns stay idempotent.
    Returns the number of rows inserted or updated by the merge query.
    The caller commits.
    """
    cur = conn.cursor()

    if replace:
        cur.execute("DELETE FROM ohlcv_1m WHERE symbol = %s", (symbol,))
        print(f" Deleted existing rows for {symbol}")

    cur.execute("""
        CREATE TEMP TABLE staging_ohlcv_1m (
            ts TIMESTAMPTZ NOT NULL,
            symbol TEXT NOT NULL,
            open DOUBLE PRECISION NOT NULL,
            high DOUBLE PRECISION NOT NULL,
            low DOUBLE PRECISION NOT NULL,
            close DOUBLE PRECISION NOT NULL,
            volume DOUBLE PRECISION NOT NULL
        ) ON COMMIT DROP
    """)

    # Build CSV in memory; faster than executemany
    buf = io.StringIO()
    for row in df.itertuples(index=False):
        buf.write(
            f"{row.ts.isoformat()},{row.symbol},"
            f"{row.open},{row.high},{row.low},{row.close},{row.volume}\n"
        )

    buf.seek(0)
    cur.copy_expert(
        """
        COPY staging_ohlcv_1m (ts, symbol, open, high, low, close, volume)
        FROM STDIN WITH (FORMAT csv)
        """,
        buf,
    )

    cur.execute(
        """
        INSERT INTO ohlcv_1m (ts, symbol, open, high, low, close, volume)
        SELECT ts, symbol, open, high, low, close, volume
        FROM staging_ohlcv_1m
        ON CONFLICT (symbol, ts) DO UPDATE SET
            open = EXCLUDED.open,
            high = EXCLUDED.high,
            low = EXCLUDED.low,
            close = EXCLUDED.close,
            volume = EXCLUDED.volume
        """
    )

    rows = cur.rowcount
    cur.execute("DROP TABLE staging_ohlcv_1m")
    cur.close()
    return rows


def migrate(symbols_filter: list[str] | None, dry_run: bool, replace: bool, verify: bool = False) -> None:
    """Run the full parquet → TimescaleDB migration.

    On reruns it imports only the new tail of each parquet file unless --replace
    is used. Everything happens in one transaction: if any symbol is unsafe or
    fails, no symbol changes.
    """
    if replace and not symbols_filter:
        sys.exit("ERROR: --replace deletes stored bars. Name the symbols with --symbols.")
    dry_run = dry_run or verify
    requested = {symbol.upper() for symbol in symbols_filter or []}

    if not PARQUET_DIR.exists():
        print(f"ERROR: Parquet directory not found: {PARQUET_DIR}")
        sys.exit(1)

    parquet_files = sorted(PARQUET_DIR.glob("*.parquet"))
    if not parquet_files:
        print(f"No parquet files found in {PARQUET_DIR}")
        sys.exit(1)

    # Build list of (path, symbol) we actually want to process
    targets: list[tuple[Path, str]] = []
    for path in parquet_files:
        slug = path.stem
        symbol = SYMBOL_MAP.get(slug)
        if symbol is None:
            print(f" Skipping unknown slug: {slug}")
            continue
        if requested and symbol not in requested:
            continue
        targets.append((path, symbol))

    not_found = requested - {symbol for _, symbol in targets}
    if not_found:
        sys.exit(f"ERROR: No parquet file for {', '.join(sorted(not_found))}. Nothing was checked or changed.")

    if not targets:
        print("No matching parquet files found.")
        return

    print(f"\n── Trading Lab — Parquet → TimescaleDB Migration ─────────────────")
    print(f" Parquet dir : {PARQUET_DIR}")
    print(f" Symbols     : {[s for _, s in targets]}")
    print(f" Mode        : {'verify' if verify else 'DRY RUN' if dry_run else ('replace' if replace else 'upsert')}")

    conn = get_connection()
    print(f" Database    : {conn.info.host}:{conn.info.port}/{conn.info.dbname}")
    print(f"──────────────────────────────────────────────────────────────────\n")
    try:
        total_inserted = import_symbols(conn, targets, dry_run, replace, verify)
    except BaseException:
        conn.close()
        print("\n Stopped. No bars were changed.")
        raise
    try:
        conn.commit()
    except Exception as exc:
        raise SystemExit(
            f"ERROR: The database did not confirm the save ({exc}), so it may or may not have happened.\n"
            "Run --verify (without --replace) and compare the bar counts and dates before retrying."
        ) from exc
    conn.close()

    print(f"\n── Done ──────────────────────────────────────────────────────────")
    if not dry_run:
        print(f" Total rows inserted: {total_inserted:,}")
    print()


def import_symbols(
    conn, targets: list[tuple[Path, str]], dry_run: bool, replace: bool, verify: bool
) -> int:
    """Check and load every symbol inside the caller's transaction."""
    cur = conn.cursor()
    if dry_run:
        conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
    else:
        # Block other writers so the bars checked are the bars added to. Reads continue.
        cur.execute("LOCK TABLE ohlcv_1m IN SHARE ROW EXCLUSIVE MODE")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS bar_time_checks (
                symbol TEXT PRIMARY KEY,
                bars BIGINT NOT NULL,
                first_ts TIMESTAMPTZ NOT NULL,
                last_ts TIMESTAMPTZ NOT NULL,
                checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )

    total_inserted = 0
    refused: list[str] = []

    for path, symbol in targets:
        print(f"[{symbol}] Loading {path.name} …")
        t0 = time.perf_counter()
        df = load_parquet(path, symbol)
        elapsed_load = time.perf_counter() - t0

        size_mb = path.stat().st_size / 1024 / 1024
        start_dt = df["ts"].min().strftime("%Y-%m-%d")
        end_dt = df["ts"].max().strftime("%Y-%m-%d")

        print(f" {len(df):>10,} bars | {start_dt} → {end_dt} | {size_mb:.1f} MB | loaded in {elapsed_load:.1f}s")

        stored = stored_range(cur, symbol)
        # Replacing always needs the full comparison: it proves the archive has every bar.
        if not (replace or verify) and times_verified(cur, symbol, stored):
            print(" Not rechecked: an earlier import verified these bars (--verify compares them all again)")
        else:
            check = check_stored_bars(read_stored_bars(cur, symbol), df)
            print(f" Stored bar times: {check.state} ({check.evidence})")
            if not (check.replaceable if replace else check.state in ("empty", "utc")):
                refused.append(f"{symbol} ({check.state})")

        if refused or verify:
            continue  # nothing will be saved, but still report on the other symbols

        delta_df = df
        if stored[0] and not replace:
            # Include the latest known timestamp so ON CONFLICT can refresh it if
            # Databento ever re-emits the final stored bar with corrected values.
            delta_df = df[df["ts"] >= stored[2]].copy()
            if delta_df.empty:
                print(f" {stored[0]:,} rows already in DB — no newer bars found")
            else:
                delta_start = delta_df["ts"].min().strftime("%Y-%m-%d %H:%M")
                delta_end = delta_df["ts"].max().strftime("%Y-%m-%d %H:%M")
                print(f" Preparing incremental load: {len(delta_df):,} candidate bars from {delta_start} → {delta_end}")

        if dry_run:
            if replace:
                print(f" [DRY RUN] Would replace {stored[0]:,} rows with {len(df):,} rows")
            else:
                print(f" [DRY RUN] Would merge {len(delta_df):,} rows")
            continue

        if not delta_df.empty:
            print(f" Inserting via COPY …", end="", flush=True)
            t1 = time.perf_counter()
            inserted = copy_to_db(conn, delta_df, symbol, replace=replace)
            elapsed_insert = time.perf_counter() - t1
            rate = inserted / elapsed_insert if elapsed_insert > 0 else 0
            print(f" {inserted:,} rows merged in {elapsed_insert:.1f}s ({rate:,.0f} rows/s)")
            total_inserted += inserted
        record_verified(cur, symbol)

    if refused:
        reason = (
            "Replacing would move, change or drop stored bars"
            if replace
            else "Could not confirm when the stored bars happened, so adding to them is unsafe"
        )
        sys.exit(f"ERROR: {reason}: {', '.join(refused)}.\nSee docs/SESSION_STRATEGIES.md#stored-bar-times.")
    return total_inserted


def parse_args():
    p = argparse.ArgumentParser(description="Migrate Databento parquet → TimescaleDB")
    p.add_argument("--symbols", "-s", nargs="+", metavar="SYM",
                   help="Only migrate these symbols (e.g. NQ ES). Default: all.")
    p.add_argument("--dry-run", action="store_true",
                   help="Print what would happen without touching the DB.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true",
                      help="Compare every stored bar with the archive. Writes nothing.")
    mode.add_argument("--replace", action="store_true",
                   help="Reload symbols if every stored bar stays the same. Needs --symbols.")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    migrate(
        symbols_filter=args.symbols,
        dry_run=args.dry_run,
        replace=args.replace,
        verify=args.verify,
    )
