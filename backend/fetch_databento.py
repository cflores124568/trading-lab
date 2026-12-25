#!/usr/bin/env python3
'''Helper for fetching, saving, and incrementally updating OHLCV-1m futures data from Databento

#Supported tickers (all on GLBX.MDP3 / CME Globex): NQ, MNQ, ES, MES, GC, MGC

# Usage
# Warning! Check cost before fetching anything... especially in this economy
    #python fetch_databento.py --check-cost --start 2024-01-01

#First time: Fetch once costs are verified:
#       python fetch_databento.py --start 2024-01-01

# Incremental update picks up from the last stored bar automatically.
# It reads the parquet archive first, because that is the file it adds to. With no
# archive it uses the DB, but only if the import has verified the stored bar times:
#       python fetch_databento.py --update

# Pull a specific date range:
#       python fetch_databento.py --start 2024-06-01 --end 2024-12-31

# Pull only certain symbols:
#       python fetch_databento.py --update --symbols NQ MNQ GC

# Setup
    pip install databento pandas pyarrow

    Either set your API key as an environment variable:
        export DATABENTO_API_KEY="db-xxxxxxxxxxxx"

    Or pass it directly:
        python fetch_databento.py --update --api-key db-xxxxxxxxxxxx
'''

import argparse
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from dotenv import load_dotenv

from bar_times import archive_times, stored_range, times_verified

load_dotenv(Path(__file__).with_name(".env"))
load_dotenv()

#Constants
DATASET = "GLBX.MDP3"      #CME Globex captures NQ, MNQ, ES, MES, GC, MGC
SCHEMA = "ohlcv-1m"
STYPE_IN = "continuous"      

#All 6 tickers. Continuous symbology: NQ.c.0 = front-month NQ, etc.
DEFAULT_SYMBOLS = ["NQ.c.0", "MNQ.c.0", "ES.c.0", "MES.c.0", "GC.c.0", "MGC.c.0"]

#One parquet file per symbol facilitates individual loads
DATA_DIR = Path(__file__).parent / "data" / "futures_1m"
COST_CAP_USD = 40.0  #abort if a single fetch costs more than this... 
FALLBACK_START = "2024-01-01T00:00:00"

#Helpers
def parquet_path(symbol: str) -> Path:
    """Return local parquet path for a given symbol slug (e.g. 'NQ.c.0')."""
    safe = symbol.replace(".", "_")   # NQ.c.0 -> NQ_c_0
    return DATA_DIR / f"{safe}.parquet"


def db_symbol(symbol: str) -> str:
    """Convert a Databento continuous symbol like NQ.c.0 to the DB symbol NQ."""
    return symbol.replace(".c.0", "").upper()


def _format_resume_ts(value) -> str | None:
    if value is None:
        return None

    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)

    last_plus_one = ts + pd.Timedelta(minutes=1)
    return last_plus_one.strftime("%Y-%m-%dT%H:%M:%S")


def check_appendable(symbols: list[str]) -> None:
    """Stop unless new bars can be added to each existing archive.

    Runs before anything is paid for. Otherwise a mismatch shows up only when
    saving, after the data has been billed.
    """
    for symbol in symbols:
        path = parquet_path(symbol)
        if not path.exists():
            continue
        types = {field.name: field.type for field in pq.read_schema(path)}
        ts = types.get("ts_event")
        try:
            if not (ts and pa.types.is_timestamp(ts) and ts.tz is None):
                raise ValueError("ts_event must be New York time without a timezone")
            wrong = [
                name for name in ("open", "high", "low", "close", "volume")
                if name not in types or not pa.types.is_integer(types[name])
            ]
            if wrong or "symbol" not in types:
                raise ValueError(f"expected whole-number prices and volume plus a symbol, got {types}")
            stored = pc.unique(pq.read_table(path, columns=["symbol"])["symbol"]).to_pylist()
            if stored not in ([], [symbol]):
                raise ValueError(f"expected only {symbol} in the symbol column, got {stored[:5]}")
            archive_times(pd.read_parquet(path, columns=["ts_event"]))
        except ValueError as exc:
            sys.exit(f"ERROR: Can't add new bars to {path.name}: {exc}. Nothing was fetched.")


def get_last_stored_ts_parquet(symbol: str) -> str | None:
    """Return the next fetch timestamp derived from the local parquet archive."""
    path = parquet_path(symbol)
    if not path.exists():
        return None

    df = pd.read_parquet(path, columns=["ts_event"])
    if df.empty:
        return None

    return _format_resume_ts(archive_times(df).max())


def get_last_stored_ts_db(symbol: str) -> str | None:
    """Return the next fetch timestamp derived from TimescaleDB max(ts)."""
    try:
        import psycopg2
    except ImportError as exc:
        raise RuntimeError(
            "psycopg2 is required for DB-backed sync state. "
            "Install backend requirements first."
        ) from exc

    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL is not set.")

    try:
        with psycopg2.connect(db_url) as conn:
            with conn.cursor() as cur:
                stored = stored_range(cur, db_symbol(symbol))
                verified = times_verified(cur, db_symbol(symbol), stored)
    except Exception as exc:
        raise RuntimeError(f"Unable to query TimescaleDB sync state: {exc}") from exc

    bars, _, last = stored
    if not bars:
        return None
    if not verified:
        raise RuntimeError(
            f"The database has {bars:,} {db_symbol(symbol)} bars with unverified times, so resuming "
            "from them could pay for the same data twice or leave a gap. "
            "See docs/SESSION_STRATEGIES.md#stored-bar-times."
        )
    return _format_resume_ts(last)


def resolve_incremental_start(symbol: str, state_source: str) -> tuple[str, str]:
    """Resolve the next fetch timestamp, archive first.

    New bars are appended to the archive, so resuming from anywhere else can
    leave a hole in it. Not knowing what the database holds is different from
    knowing it is empty: only an empty one falls back to the default start.
    """
    if state_source in ("auto", "parquet"):
        parquet_ts = get_last_stored_ts_parquet(symbol)
        if parquet_ts is not None:
            return parquet_ts, "parquet"

    if state_source in ("auto", "db"):
        try:
            db_ts = get_last_stored_ts_db(symbol)
        except RuntimeError as exc:
            print(f"ERROR: {exc}")
            print(
                "To choose the range yourself, replace --update with --start. To ignore the "
                f"database and start from {FALLBACK_START}, add --state-source parquet."
            )
            sys.exit(1)
        if db_ts is not None:
            return db_ts, "db"

    return FALLBACK_START, "fallback"


def load_client(api_key: str | None):
    """Import databento and return an authenticated Historical client."""
    try:
        import databento as db
    except ImportError:
        print("ERROR: databento not installed. Run: pip install databento")
        sys.exit(1)

    key = api_key or os.environ.get("DATABENTO_API_KEY")
    if not key:
        print(
            "ERROR: No API key found.\n"
            "Set DATABENTO_API_KEY environment variable or pass --api-key."
        )
        sys.exit(1)

    return db.Historical(key)


def check_cost(client, symbols: list[str], start: str, end: str) -> float:
    """
    Query Databento's cost estimate API and print a breakdown.
    Returns the total estimated cost in USD.
    """
    print(f"\n── Cost check ───────────────────────────────────────────")
    print(f"  Dataset  : {DATASET}")
    print(f"  Schema   : {SCHEMA}")
    print(f"  Symbols  : {symbols}")
    print(f"  Start    : {start}")
    print(f"  End      : {end}")
    print(f"─────────────────────────────────────────────────────────")

    try:
        cost = client.metadata.get_cost(
            dataset = DATASET,
            schema = SCHEMA,
            symbols = symbols,
            stype_in = STYPE_IN,
            start = start,
            end = end,
        )
    except Exception as e:
        print(f"ERROR fetching cost estimate: {e}")
        sys.exit(1)

    print(f"  Estimated cost : ${cost:.4f} USD")
    print(f"  Safety cap     : ${COST_CAP_USD:.2f} USD")

    if cost > COST_CAP_USD:
        print(f"\n   Cost exceeds safety cap of ${COST_CAP_USD:.2f}.")
        print(f"     Raise COST_CAP_USD in this script if you want to proceed.")
    else:
        print(f"\n   Cost is within cap. Safe to pull.")

    return cost


def fetch_and_save(
    client,
    symbols:list[str],
    start: str,
    end: str,
    dry_run: bool = False,
) -> None:
    """
    Fetch OHLCV-1m data for all symbols in one API call, then split by
    symbol and save/append to individual parquet files.

    Databento returns all symbols interleaved in a single response —
    we split on the 'symbol' column after converting to DataFrame.
    """
    check_appendable(symbols)
    cost = check_cost(client, symbols, start, end)

    if dry_run:
        print("\n  Dry run — skipping actual fetch.")
        return

    if cost > COST_CAP_USD:
        print("\nAborting fetch due to cost cap. Use --check-cost to investigate.")
        sys.exit(1)

    if cost == 0.0:
        print("\nNothing new to fetch (cost = $0.00). Already up to date.")
        return

    print(f"\nFetching data...")

    try:
        store = client.timeseries.get_range(
            dataset = DATASET,
            schema = SCHEMA,
            symbols = symbols,
            stype_in = STYPE_IN,
            start = start,
            end = end,
        )
    except Exception as e:
        print(f"ERROR during fetch: {e}")
        sys.exit(1)

    # Convert to DataFrame  prices arrive as fixed-point int64 (÷1e9 = dollars)
    # map_symbols=True adds a human-readable 'symbol' column (e.g. 'NQ') alongside instrument_id
    df = store.to_df(
        price_type = "fixed",     # keep as float — databento-python handles ÷1e9
        map_symbols = True,
        tz = "America/New_York",
    )

    if df.empty:
        print("No data returned for the requested range.")
        return

    df.columns = df.columns.str.lower()

    # ts_event is the index after to_df() reset so we can work with it
    df = df.reset_index()

    #Strip timezone info since tz-sensitive datetimes can cause issues with some pandas ops
    df["ts_event"] = pd.to_datetime(df["ts_event"]).dt.tz_localize(None)

    keep = ["ts_event", "open", "high", "low", "close", "volume", "symbol"]
    df = df[[c for c in keep if c in df.columns]]

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    #Split by symbol and save/append individually
    fetched_symbols = df["symbol"].unique()
    print(f"\nSaving {len(df):,} bars across {len(fetched_symbols)} symbol(s)...\n")

    for sym in fetched_symbols:
        sym_df = df[df["symbol"] == sym].copy()
        path = parquet_path(sym + ".c.0") if not sym.endswith(".c.0") else parquet_path(sym)

        if path.exists():
            existing = pd.read_parquet(path)
            existing["ts_event"] = pd.to_datetime(existing["ts_event"])
            combined = (pd.concat([existing, sym_df]).drop_duplicates(subset=["ts_event"]).sort_values("ts_event").reset_index(drop=True))
        else:
            combined = sym_df.sort_values("ts_event").reset_index(drop=True)

        combined.to_parquet(path, index=False)

        start_dt = combined["ts_event"].min().strftime("%Y-%m-%d")
        end_dt = combined["ts_event"].max().strftime("%Y-%m-%d")
        size_mb = path.stat().st_size / 1024 / 1024

        print(
            f"  {sym:<6}  {len(combined):>8,} bars  "
            f"{start_dt} → {end_dt}  "
            f"({size_mb:.2f} MB)  → {path}"
        )

    print(f"\n✓ Done. Total cost this pull: ${cost:.4f} USD")


#CLI 
def parse_args():
    p = argparse.ArgumentParser(
        description="Fetch and incrementally update Databento OHLCV-1m futures data.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    p.add_argument(
        "--api-key", "-k",
        default=None,
        help="Databento API key. Falls back to DATABENTO_API_KEY env var.",
    )
    p.add_argument(
        "--symbols", "-s",
        nargs="+",
        default=None,
        metavar="SYM",
        help=(
            "Space-separated list of base symbols to fetch. "
            "e.g. --symbols NQ MNQ GC  "
            "Defaults to all 6: NQ MNQ ES MES GC MGC"
        ),
    )
    p.add_argument(
        "--start",
        default=None,
        help="Start date/datetime (ISO 8601). e.g. 2024-01-01 or 2024-01-01T09:30:00",
    )
    p.add_argument(
        "--end",
        default=None,
        help="End date/datetime (ISO 8601). Defaults to now.",
    )
    p.add_argument(
        "--update", "-u",
        action="store_true",
        help=(
            "Incremental update mode. Reads the last stored timestamp per symbol "
            "and fetches only new bars. Ignores --start."
        ),
    )
    p.add_argument(
        "--check-cost",
        action="store_true",
        help="Only estimate cost — do not fetch any data.",
    )
    p.add_argument(
        "--state-source",
        choices=["auto", "db", "parquet"],
        default="auto",
        help=(
            "Where incremental update mode reads the last synced timestamp from. "
            "'auto' prefers parquet, then TimescaleDB, then FALLBACK_START. "
            "'db' enforces DB-only and needs verified bar times. 'parquet' ignores the DB."
        ),
    )
    p.add_argument(
        "--cost-cap",
        type=float,
        default=COST_CAP_USD,
        metavar="USD",
        help=f"Abort if estimated cost exceeds this amount. Default: ${COST_CAP_USD:.2f}",
    )
    p.add_argument(
        "--list",
        action="store_true",
        help="List all locally stored datasets and exit.",
    )
    return p.parse_args()


def list_local_data():
    """Print a summary of all locally stored parquet files."""
    if not DATA_DIR.exists() or not any(DATA_DIR.glob("*.parquet")):
        print("No local data found. Run a fetch first.")
        return

    print(f"\n── Local datasets ({DATA_DIR}) ──────────────────────────")
    print(f"  {'Symbol':<10} {'Bars':>10} {'Start':>12} {'End':>12} {'Size':>8}")
    print(f"  {'-'*10} {'-'*10} {'-'*12} {'-'*12} {'-'*8}")

    total_bars  = 0
    total_bytes = 0

    for path in sorted(DATA_DIR.glob("*.parquet")):
        df = pd.read_parquet(path)
        sym = path.stem.replace("_c_0", "").upper()
        bars = len(df)
        start_dt = pd.to_datetime(df["ts_event"]).min().strftime("%Y-%m-%d")
        end_dt = pd.to_datetime(df["ts_event"]).max().strftime("%Y-%m-%d")
        size_mb = path.stat().st_size / 1024 / 1024

        print(f"  {sym:<10} {bars:>10,} {start_dt:>12} {end_dt:>12} {size_mb:>7.2f}MB")
        total_bars += bars
        total_bytes += path.stat().st_size

    print(f"  {'─'*56}")
    print(f"  {'TOTAL':<10} {total_bars:>10,} {'':>12} {'':>12} {total_bytes/1024/1024:>7.2f}MB")
    print()


def main():
    global COST_CAP_USD

    args = parse_args()
    COST_CAP_USD = args.cost_cap

    if args.list:
        list_local_data()
        return

    #Resolve symbols
    if args.symbols:
        #If user passed base symbols like "NQ MNQ" append .c.0 for continuous
        symbols = [
            s if s.endswith(".c.0") else f"{s}.c.0"
            for s in args.symbols
        ]
    else:
        symbols = DEFAULT_SYMBOLS

    #Resolve date range 
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    end = args.end or yesterday
    if args.update:
        # Per-symbol incremental: find the oldest "last synced" date across requested symbols
        # and use that as the global start. Each symbol's data will still be deduplicated on
        # merge, so slight over-fetch on already-current symbols is fine.
        starts: list[str] = []
        print("Incremental update mode.")
        print(f"State source preference: {args.state_source}")
        for sym in symbols:
            start_ts, source = resolve_incremental_start(sym, args.state_source)
            starts.append(start_ts)
            print(f"  {sym:<8} resume from {start_ts} ({source})")

        start = min(starts)
        print(f"Fetching from {start} → {end}")
    else:
        start = args.start or FALLBACK_START

    client = load_client(args.api_key)
    fetch_and_save(client=client, symbols=symbols, start=start, end=end, dry_run=args.check_cost)

if __name__ == "__main__":
    main()
