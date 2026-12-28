import io
import time
import uuid
from datetime import datetime
from pathlib import Path
import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import HTTPException

from bar_times import archive_times

_PARQUET_DIR = Path(__file__).resolve().parent.parent / "data" / "futures_1m"
REQUIRED_COLUMNS = {"open", "high", "low", "close", "volume"}
# Canonical interval strings used in backend

VALID_INTERVALS: set[str] = {"1min", "5min", "10min", "15min", "30min", "1h", "4h", "1d", "1w"} #All values must also appear in RESAMPLE_RULES
# Map frontend Interval.value aliases canonical backend string
# constants.ts uses short aliases (value="1m") for URLs/selectors but sends
# resampleRule ("1min") to the API.  Accept both so neither the router nor
# the frontend has to do any translation.
_NORMALISE_INTERVAL: dict[str, str] = {
    # Short aliases -> canonical 
    "1m": "1min",
    "5m": "5min",
    "10m": "10min",
    "15m": "15min",
    "30m": "30min",
    #Already canonical since identity entries always let normalise() succeed
    "1min": "1min",
    "5min": "5min",
    "10min": "10min",
    "15min": "15min",
    "30min": "30min",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
    "1w": "1w",
    #yfinance alias used by LIVE_CHART_INTERVALS
    "1wk": "1w",
}
# Pandas resample frequendcy string for each canonical intergal
_RESAMPLE_RULES: dict[str, str] = {
    "1min": "1min",
    "5min": "5min",
    "10min": "10min",
    "15min": "15min",
    "30min": "30min",
    "1h": "1h",
    "4h": "4h",
    # "1d" and "1w" group by trading day (see resample_ohlcv), not this map,
    # but they're included so VALID_INTERVALS stays the single source of truth.
    "1d": "1D",
    "1w": "1W-MON"
}

# Databento continuous contract -> human readable contract
# Mirrors DATABENTO_SYMBOLS in frontend/src/constants.ts.
# GC is included even though it's missing data, Databento Comex/Globex issue
# load_parquet will still work, the user just gets fewer bars than expected.
_PARQUET_SYMBOLS: dict[str, str] = {
    "NQ_c_0": "NQ",
    "MNQ_c_0": "MNQ",
    "ES_c_0": "ES",
    "MES_c_0": "MES",
    "GC_c_0": "GC",
    "MGC_c_0": "MGC"
}

FUTURES_SYMBOLS = { #yfinance tickers for live chart only, not backtesting
    "NQ": "NQ=F",
    "MNQ": "MNQ=F",
    "ES": "ES=F",
    "MES": "MES=F",
    "GC": "GC=F",
    "MGC": "MGC=F",
}

FREQ_MAP = {
    "1min":  "1min",
    "5min":  "5min",
    "10min": "10min",
    "15min": "15min",
    "30min": "30min",
    "1h": "1h",
    "4h": "4h",
    # 1d and 1w intentionally excluded; generate_sample_data produces 1-min bars,
    # callers resample themselves via resample_ohlcv if they want bigger bars.
}

def normalise_interval(raw: str) -> str:
    """Translate any interval string the frontend might send into the canonical backend form.
 
    Accepts both short aliases like `"1m"`, `"15m"` and the canonical forms like `"1min"`,
    `"15min"`, plus yfinance quirks like `"1wk"`. Raises ValueError for anything unknown
    so bad input fails loudly instead of silently doing nothing.
    """
    canonical = _NORMALISE_INTERVAL.get(raw)
    if canonical is None:
        raise ValueError(
            f"Unkown interval `{raw}`."
            f"Valid values: {sorted(_NORMALISE_INTERVAL)}"
        )
    return canonical

#Lazy import to keep dataset_store import at call time so works regadless of import location
def _store():
    from services.dataset_store import dataset_store
    return dataset_store


def _db_configured() -> bool:
    from services.db import db_configured
    return db_configured()


def _persist_dataset_info(info: dict, locator: dict | None = None) -> None:
    """Write dataset metadata to Postgres when the app is DB-backed.

    I want `dataset_id` to mean something beyond this one process, so if the
    DB is configured and the registry write fails, I fail loudly here instead
    of pretending we have durable state.
    """
    if not _db_configured():
        return

    from services.dataset_repo import save_dataset_info

    try:
        save_dataset_info(info, locator=locator)
    except Exception as exc:
        raise RuntimeError(f"Dataset registry save failed: {exc}") from exc

#Internal helpers
def _extract_arrays(df: pd.DataFrame) -> dict:
    """Pull OHLCV columns out as contiguous float64 numpy arrays.
 
    Pre-extracting these avoids repeated `.to_numpy()` calls later and
    gives the C++ kernel the memory layout it wants; no copies at call time.
    """
    return {    #Convert candle columns to numpy arrays to avoid repeated function calls from indicators 
        "open": np.ascontiguousarray(df["open"].to_numpy(np.float64)), #Force float64 and continguos memory for quicker C++
        "high": np.ascontiguousarray(df["high"].to_numpy(np.float64)),
        "low": np.ascontiguousarray(df["low"].to_numpy(np.float64)), 
        "close": np.ascontiguousarray(df["close"].to_numpy(np.float64)),
        "volume": np.ascontiguousarray(df["volume"].to_numpy(np.float64)),
    }

def _store_dataset(
    df: pd.DataFrame,
    name: str,
    source: str = "parquet",
    symbol: str | None = None,
    interval: str | None = None,
    tick_size: float | None = None,
    tick_value: float | None = None,
    dataset_id: str | None = None,
    locator: dict | None = None,
    persist: bool = True,
) -> dict:
    dataset_id = dataset_id or str(uuid.uuid4())
    info = {
        "dataset_id": dataset_id,
        "name": name,
        "rows": len(df),
        "columns": list(df.columns),
        "start_date": df.index.min().isoformat(),
        "end_date": df.index.max().isoformat(),
        "uploaded_at": datetime.utcnow().isoformat(),
        "source": source
    }
    if symbol:
        info["symbol"] = symbol.upper()
    if interval:
        info["interval"] = interval
    if tick_size is not None:
        info["tick_size"] = float(tick_size)
    if tick_value is not None:
        info["tick_value"] = float(tick_value)
    _store()[dataset_id] = {
        "info": info,
        "df": df,
        "arrays": _extract_arrays(df)
    }
    if persist:
        _persist_dataset_info(info, locator=locator)
    return info


def _normalise_loaded_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Clean a raw OHLCV frame into the shape the rest of the app expects."""
    df = df.copy()

    # Keep the UTC label, like database bars. Without it the listed dates can't
    # be used to slice, and browsers read trade times as local time.
    df.index = pd.DatetimeIndex(archive_times(df), name="date")

    df.columns = df.columns.str.lower()
    ohlcv_cols = [c for c in ["open", "high", "low", "close", "volume"] if c in df.columns]
    df = df[ohlcv_cols].copy()

    price_cols = [c for c in ["open", "high", "low", "close"] if c in df.columns]
    df[price_cols] = df[price_cols] / 1e9

    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"Dataset is missing required columns: {missing}")

    df[list(REQUIRED_COLUMNS)] = df[list(REQUIRED_COLUMNS)].astype(np.float64)
    df.sort_index(inplace=True)
    if df.index.duplicated().any():
        df = df[~df.index.duplicated(keep="last")]

    return df


def _slice_and_resample_frame(
    df: pd.DataFrame,
    interval: str | None,
    source: str | None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """Build candles, then pick them by start time so a range never cuts one short."""
    if interval and interval != source and not df.empty:
        df = resample_ohlcv(df, interval, source)
    if start_date:
        df = df.loc[start_date:]
    if end_date:
        df = df.loc[:end_date]

    return df


def _load_parquet_frame(
    symbol: str,
    interval: str = "1min",
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[pd.DataFrame, str, str]:
    """Read one Databento parquet dataset and return a ready-to-store frame."""
    symbol_key = symbol if symbol.endswith("_c_0") else f"{symbol}_c_0"

    known_symbol_keys = set(_PARQUET_SYMBOLS.keys())
    if symbol_key not in known_symbol_keys:
        valid = [_PARQUET_SYMBOLS[s] for s in known_symbol_keys]
        raise ValueError(f"Unknown symbol '{symbol}'. Valid symbols: {valid}")

    path = _PARQUET_DIR / f"{symbol_key}.parquet"
    if not path.exists():
        raise FileNotFoundError(
            f"Parquet file not found for '{symbol}' at {path}. "
            "Run fetch_databento.py to download data first."
        )

    interval = normalise_interval(interval)
    df = pd.read_parquet(path)
    df = _normalise_loaded_frame(df)
    df = _slice_and_resample_frame(df, interval, "1min", start_date=start_date, end_date=end_date)

    if df.empty:
        raise ValueError(
            f"No data for '{symbol}' in the requested date range "
            f"({start_date or 'start'} → {end_date or 'end'})."
        )

    label = _PARQUET_SYMBOLS.get(symbol_key, symbol)
    return df, label, interval


def _build_sample_frame(
    bars: int,
    interval: str,
    base_price: float,
    seed: int,
) -> pd.DataFrame:
    """Generate the synthetic bar frame without storing it yet."""
    interval = normalise_interval(interval)
    if interval not in FREQ_MAP:
        raise ValueError(f"Invalid interval '{interval}'. Must be one of: {list(FREQ_MAP)}.")

    rng = np.random.default_rng(seed)
    freq = FREQ_MAP.get(interval, "1min")
    dates = pd.bdate_range(start="2024-01-02 09:30", periods=bars, freq=freq)

    dt = 1.0 / (bars / 5)
    vol = 0.22
    drift = 0.08
    mean_rev = 0.025

    prices = np.zeros(bars)
    prices[0] = base_price

    for i in range(1, bars):
        dW = rng.normal(0, np.sqrt(dt))
        revert = mean_rev * (base_price - prices[i - 1]) * dt
        prices[i] = prices[i - 1] * np.exp((drift - 0.5 * vol**2) * dt + vol * dW) + revert

    if not np.all(np.isfinite(prices)):
        raise RuntimeError("Price simulation produced non-finite values (NaN or Inf). Check simulation parameters.")
    if np.any(prices <= 0):
        raise RuntimeError("Price simulation produced zero or negative prices. Check simulation parameters.")

    noise_range = prices * 0.0025
    highs = prices + rng.uniform(0, 1, bars) * noise_range
    lows  = prices - rng.uniform(0, 1, bars) * noise_range
    opens = prices + rng.normal(0, 0.5, bars) * noise_range
    volume = rng.integers(800, 120_000, size=bars).astype(float)

    df = pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": prices, "volume": volume},
        index=dates,
    )
    df.index.name = "date"
    return df

def _bar_length(interval: str) -> pd.Timedelta:
    return pd.Timedelta("7D" if interval == "1w" else _RESAMPLE_RULES[interval])


def _trading_dates(index: pd.DatetimeIndex, interval: str) -> pd.DatetimeIndex:
    """Label each moment with its futures trading day, or that week's Monday."""
    utc = index if index.tz is not None else index.tz_localize("UTC")
    trading_day = (utc.tz_convert("America/New_York").tz_localize(None) + pd.Timedelta(hours=6)).normalize()
    if interval == "1w":
        trading_day -= pd.to_timedelta(trading_day.weekday, unit="D")
    return trading_day.tz_localize(index.tz)


def _require_whole_bars(index: pd.DatetimeIndex, source: str | None, interval: str) -> None:
    """Refuse to build candles from bars that would each belong to two of them.

    A 4h bar can hold the end of one trading day and the start of the next, and
    nothing can separate those prices again.
    """
    # Never guess from the gaps between bars: missing bars make them look longer.
    if source is None:
        raise ValueError(
            f"This dataset doesn't say its bar size, so it can't be combined into {interval} candles. "
            "Upload it again with an interval, or request it as stored."
        )
    if source in ("1d", "1w"):
        # Weekend dates mean calendar days, where Sunday holds Monday's open.
        fits = (source, interval) == ("1d", "1w") and (_trading_dates(index, "1d").weekday < 5).all()
    else:
        start = index.as_unit("ns")
        end = start + _bar_length(source) - pd.Timedelta(1, "ns")  # Bars can start mid-minute.
        if interval in ("1d", "1w"):
            fits = _trading_dates(start, interval).equals(_trading_dates(end, interval))
        else:
            rule = _RESAMPLE_RULES[interval]
            fits = start.floor(rule).equals(end.floor(rule))
    if not fits:
        raise ValueError(
            f"These {source} bars can't be combined into {interval} candles without "
            f"mixing prices from two of them. Load the data at {interval} instead."
        )


#OHLCV resampler
def resample_ohlcv(df: pd.DataFrame, interval: str, source: str | None) -> pd.DataFrame:
    """Resample OHLCV bars of size `source` to longer intervals up to weekly

    Raises ValueError if any bar would belong to two candles. Candles are always
    cut in UTC, whatever timezone the bars carry.

    Accepts aliases like `"1m"` or canonical strings like `"1min"` — both work fine.
    Intraday intervals use pandas resample. Daily and weekly group by futures trading
    day, which runs from 18:00 to 17:00 New York and is labeled with the date it ends
    on. Weeks start on Monday's trading day. db.candle_start() is the SQL version.
    """
    interval = normalise_interval(interval)
    if df.index.tz is not None:
        df = df.tz_convert("UTC")
    _require_whole_bars(df.index, source, interval)

    agg_funcs: dict[str, str] = {
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum"
    }
    # Used vectorized .agg(dict) from day 1 instead of .apply() or manual loops
    # because preprocessing years of 1m futures data needs to be instant
    # The real speed bottleneck is my C++ kernel anyway this just keeps Python out of the way.   
    agg={k: v for k, v in agg_funcs.items() if k in df.columns}

    if interval in ("1d", "1w"):
        out = df.groupby(_trading_dates(df.index, interval)).agg(agg)
        out.index.name = "date"
        return out.dropna(subset=["close"])

    # Intraday: standard pandas resample 
    rule = _RESAMPLE_RULES[interval]
    resampled = df.resample(rule).agg(agg)
    resampled.dropna(subset=["close"], inplace=True)
    return resampled

#Parquet loader for Databento 
def list_parquet_symbols() -> list[dict]:
    """Scan the parquet directory and return metadata for each futures dataset.

    Each file corresponds to a Databento continuous contract (e.g. "NQ_c_0").
    The returned metadata includes:

    - symbol_key: canonical dataset identifier (e.g. "NQ_c_0")
    - symbol: human-readable symbol (e.g. "NQ")
    - path: file location
    - rows: number of bars
    - start_date / end_date: timestamp range
    - size_mb: file size

    Only the `ts_event` column is read so the scan remains fast even with
    multi-million-row parquet files.
    """
    if not _PARQUET_DIR.exists():
        return []
 
    results = []
    for path in sorted(_PARQUET_DIR.glob("*.parquet")):
        symbol_key = path.stem                            # "NQ_c_0"
        label = _PARQUET_SYMBOLS.get(symbol_key, symbol_key)    # "NQ"
 
        try:
            # Read only the timestamp column to get range without loading all data
            meta_df = pd.read_parquet(path, columns=["ts_event"])
            ts = archive_times(meta_df)
            results.append({
                "symbol_key": symbol_key,
                "symbol": label,
                "path": str(path),
                "rows": len(meta_df),
                "start_date": ts.min().isoformat(),
                "end_date": ts.max().isoformat(),
                "size_mb": round(path.stat().st_size / 1024 / 1024, 2),
            })
        except Exception as exc:
            # Surface a warning but don't crash the whole list
            results.append({
                "symbol_key": symbol_key,
                "symbol": label,
                "path": str(path),
                "error": str(exc),
            })
 
    return results

def load_parquet(
    symbol: str,
    interval: str  = "1min",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Load a Databento parquet dataset for a futures symbol.

    Accepts either the short symbol ("NQ", "ES") or the canonical dataset key
    ("NQ_c_0"). The loader:

    - normalises Databento timestamps (`ts_event`) to `date`
    - converts them from New York time to UTC
    - drops unused columns
    - validates required OHLCV fields
    - optionally slices by date range
    - resamples to larger intervals if requested

    The dataset is registered in `dataset_store` and a DatasetInfo
    metadata dict is returned.
    """
    symbol_key = symbol if symbol.endswith("_c_0") else f"{symbol}_c_0"
    df, label, interval = _load_parquet_frame(
        symbol=symbol,
        interval=interval,
        start_date=start_date,
        end_date=end_date,
    )

    name = f"{label} {interval} (Databento)"
    return _store_dataset(
        df,
        name=name,
        source="databento",
        symbol=label,
        interval=interval,
        locator={
            "source": "databento",
            "symbol": symbol_key,
            "interval": interval,
            "start_date": start_date,
            "end_date": end_date,
        },
    )

def get_candles(
    dataset_id: str,
    interval: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int | None = None,
) -> list[dict]:
    """Fetch bars from a loaded dataset in Lightweight Charts expected format
 
    Returns a list of `{ time, open, high, low, close, volume }` dicts where `time`
    is unix seconds, what the chart library wants, not ISO strings. Resamples on the
    fly if the requested interval is bigger than the stored resolution, slices by
    candle start time, then applies `limit` to cap the response to the most recent N bars.
    Omit the interval for bars as stored. Raises ValueError if the stored bars don't fit
    whole into the requested candles.
    Nothing gets stored, it's just a read + reshape.
    """
    dataset = get_dataset(dataset_id)
    df = dataset["df"].copy()
 
    # Normalise interval alias before any resampling
    if interval:
        interval = normalise_interval(interval)
 
    source = _NORMALISE_INTERVAL.get(dataset.get("info", {}).get("interval"))
    df = _slice_and_resample_frame(df, interval, source, start_date, end_date)
 
    if limit is not None and limit > 0:
        df = df.tail(limit)
 
    # Convert DatetimeIndex to unix seconds per Lightweight Charts needs
    df = df.reset_index()
    time_col = df.columns[0]                        # 'date' or 'ts_event'
    df[time_col] = pd.to_datetime(df[time_col], utc=True)
 
    records = []
    for row in df.itertuples(index=False):
        ts = getattr(row, time_col)
        records.append({
            "time": int(ts.timestamp()),
            "open": round(float(row.open), 2),
            "high": round(float(row.high), 2),
            "low":  round(float(row.low), 2),
            "close": round(float(row.close), 2),
            "volume": int(row.volume),
        })
 
    return records
 
def fetch_yfinance_intraday(
        symbol_key: str, 
        interval: str="5m",
        period: str ="60d"
    ) -> tuple[pd.DataFrame, dict]:
    """Pull recent OHLCV bars from Yahoo Finance for a supported futures symbol.
 
    Only useful for the live chart preview. yfinance tickers like `"NQ=F"` aren't
    valid for backtesting. 
    Flattens the MultiIndex yfinance ≥0.2 sometimes returns,normalises column names 
    to lowercase and returns the DataFrame plus a metadata dict.
    Raises HTTPException (not ValueError) so FastAPI can surface it cleanly.
    """
    if symbol_key not in FUTURES_SYMBOLS:
        raise HTTPException(400, f"Unsupported symbol: {symbol_key}. Use: {list(FUTURES_SYMBOLS.keys())}")
    
    ticker = FUTURES_SYMBOLS[symbol_key]
    try:
        raw = yf.download(
            tickers=ticker,
            period=period,
            interval=interval,
            progress=False,
            repair=True,
            auto_adjust=True,
            prepost=False
        )
        if raw.empty:
            raise ValueError("No data returned from Yahoo Finance!")
        # yfinance >= 0.2 may return a MultiIndex so flatten it
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        df = raw[["Open", "High", "Low", "Close", "Volume"]].copy()
        df.index.name = "timestamp"
        df.reset_index(inplace=True)
        df["timestamp"] = df["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")
        metadata = {
            "source": "yfinance",
            "symbol": ticker,
            "interval": interval,
            "fetched_at": datetime.utcnow().isoformat(),
            "rows": len(df),
        }
        return df, metadata
    except ModuleNotFoundError as exc:
        missing = exc.name or "a required dependency"
        raise HTTPException(
            503,
            f"Live preview dependency missing: {missing}. "
            "Reinstall backend requirements to restore Yahoo Finance previews.",
        ) from exc
    except Exception as e:
        raise HTTPException(503, f"yfinance fetch failed: {str(e)}")

# Every dashboard load asks Yahoo for the same few symbol/interval/period combos
# and each round trip costs ~2s. Holding the result for a minute keeps reloads
# fast without making the live panels meaningfully stale.
YFINANCE_CACHE_SECONDS = 60
_yfinance_cache: dict[tuple[str, str, str], tuple[float, pd.DataFrame, dict]] = {}

def fetch_yfinance_intraday_cached(
        symbol_key: str,
        interval: str = "5m",
        period: str = "60d"
    ) -> tuple[pd.DataFrame, dict]:
    """Same as fetch_yfinance_intraday, but reuses a result fetched in the last minute.

    Only meant for the live chart preview. Failures aren't cached, so a Yahoo
    hiccup gets retried on the next request.
    """
    cache_key = (symbol_key, interval, period)
    cached = _yfinance_cache.get(cache_key)
    if cached and time.monotonic() - cached[0] < YFINANCE_CACHE_SECONDS:
        return cached[1].copy(), dict(cached[2])

    df, metadata = fetch_yfinance_intraday(symbol_key, interval, period)
    _yfinance_cache[cache_key] = (time.monotonic(), df, metadata)
    return df.copy(), dict(metadata)

def load_csv(file_bytes: bytes, name: str, interval: str | None = None) -> dict:
    """Parse raw CSV bytes into a validated OHLCV dataset and register it in the store.
 
    Handles messy real-world CSVs — trims column names, coerces dates and numerics with
    `errors='coerce'` so bad rows fail loudly with a count instead of silently dropping.
    Also checks for high < low and negative volume since those will silently destroy
    backtest results if they slip through. Returns the same DatasetInfo dict shape as
    every other loader. `interval` is the size of each bar; without it the bars can be
    read as stored but not combined into larger candles.
    """
    if interval:
        interval = normalise_interval(interval)
    if not file_bytes:
        raise ValueError("File is empty.")
    if not name or not name.strip():
        raise ValueError("Dataset name cannot be empty.")

    try:
        buf = io.BytesIO(file_bytes)
        header = pd.read_csv(buf, nrows=0)
        buf.seek(0)  #rewind so we can read the full file next
    except Exception as e:
        raise ValueError(f"Failed to read CSV file: {e}") from e

    cols = header.columns.str.strip().str.lower()
    if cols.empty:
        raise ValueError("CSV file has no columns.")

    date_col = next((c for c in ["date", "datetime"] if c in cols), None)

    try:
        df = pd.read_csv(buf, parse_dates=[date_col] if date_col else [])
    except Exception as e:
        raise ValueError(f"Failed to parse CSV: {e}") from e

    #Normalize again on full df since read_csv doesn't inherit our earlier header inspection
    df.columns = df.columns.str.strip().str.lower()

    if df.empty:
        raise ValueError("CSV file contains no data rows.")

    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"CSV missing required columns: {missing}. Expected: {REQUIRED_COLUMNS}")

    if "date" not in df.columns and "datetime" not in df.columns:
        raise ValueError("CSV needs a 'date' or 'datetime' column.")

    #errors='coerce' turns unparseable dates into NaT, so we can count bad rows 
    time_col = "date" if "date" in df.columns else "datetime"
    # Times with an offset become UTC, even if the offset changes partway through.
    # Times without one already mean UTC.
    has_offset = not pd.api.types.is_datetime64_dtype(df[time_col])
    df[time_col] = pd.to_datetime(df[time_col], errors='coerce', utc=has_offset)

    invalid_dates = df[time_col].isna().sum()
    if invalid_dates == len(df):
        raise ValueError(f"Column '{time_col}' contains no valid dates.")
    if invalid_dates > 0:
        raise ValueError(
            f"Column '{time_col}' contains {invalid_dates} unparseable date(s). "
            "Ensure all rows have a valid date/datetime value."
        )

    #Same coerce method for numeric columns to turn bad values into NaN 
    for col in REQUIRED_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors='coerce')
        bad_rows = df[col].isna().sum()
        if bad_rows == len(df):
            raise ValueError(f"Column '{col}' contains no valid numeric values.")
        if bad_rows > 0:
            raise ValueError(
                f"Column '{col}' contains {bad_rows} non-numeric value(s). "
                "All OHLCV columns must be numeric."
            )
        
    # Use float64 to prevent hidden conversipns when passing arrays to numpy or C++
    df[list(REQUIRED_COLUMNS)] = df[list(REQUIRED_COLUMNS)].astype(np.float64)

    if (df["high"] < df["low"]).any():
        raise ValueError("Data integrity error: some 'high' values are less than 'low' values.")
    if (df["volume"] < 0).any():
        raise ValueError("Data integrity error: 'volume' column contains negative values.")

    df.set_index(time_col, inplace=True)
    df.sort_index(inplace=True)

    # Duplicate timestamps would cause subtle bugs in backtesting and indicator calculations
    if df.index.duplicated().any():
        dupe_count = df.index.duplicated().sum()
        raise ValueError(
            f"Timestamp index contains {dupe_count} duplicate(s). "
            "Each row must have a unique timestamp."
        )
    
    if interval and (df.index.to_series().diff() < _bar_length(interval)).any():
        raise ValueError(f"Some rows are closer together than {interval}, so they can't be {interval} bars.")

    return _store_dataset(df, name=name, source="csv", interval=interval)

def generate_sample_data(
    name: str = "NQ_sample_1min",
    bars: int = 2000,
    interval: str = "1min",
    base_price: float = 20500.0,
    seed: int = 42,
) -> dict:
    """Generate synthetic OHLCV bars using GBM with a bit of mean reversion.
 
    Seeded so the same inputs always produce the same data — keeps tests reproducible.
    Uses `bdate_range` so you don't get weekend bars. The mean reversion term stops
    prices from drifting too far from `base_price` over long runs. Good enough for
    strategy smoke tests; not a real market simulator.
    """
    if not name or not name.strip():
        raise ValueError("Dataset name cannot be empty.")
    if not isinstance(bars, int) or bars < 2:
        raise ValueError(f"'bars' must be an integer >= 2, got {bars!r}.")
    if bars > 1_000_000:
        raise ValueError(f"'bars' exceeds maximum allowed value of 1,000,000 (got {bars}).")
    if not isinstance(base_price, (int, float)) or base_price <= 0:
        raise ValueError(f"'base_price' must be a positive number, got {base_price!r}.")
    if not isinstance(seed, int) or seed < 0:
        raise ValueError(f"'seed' must be a non-negative integer, got {seed!r}.")

    df = _build_sample_frame(
        bars=bars,
        interval=interval,
        base_price=base_price,
        seed=seed,
    )

    return _store_dataset(
        df,
        name=name,
        source="synthetic",
        interval=normalise_interval(interval),
        locator={
            "source": "synthetic",
            "bars": bars,
            "interval": normalise_interval(interval),
            "base_price": float(base_price),
            "seed": seed,
        },
    )


def _get_persisted_dataset_record(dataset_id: str) -> dict | None:
    """Look up a dataset row in Postgres when the registry is enabled."""
    if not _db_configured():
        return None

    from services.dataset_repo import get_dataset_record
    return get_dataset_record(dataset_id)


def _list_persisted_datasets() -> list[dict]:
    """Return persisted dataset rows, or nothing when the DB isn't configured."""
    if not _db_configured():
        return []

    from services.dataset_repo import list_datasets as list_persisted
    return list_persisted()


def _dataset_info_from_record(record: dict) -> dict:
    """Trim a registry row down to the DatasetInfo shape the API already uses."""
    return {
        "dataset_id": record["dataset_id"],
        "name": record["name"],
        "rows": int(record.get("rows", 0)),
        "columns": list(record.get("columns", [])),
        "start_date": record.get("start_date"),
        "end_date": record.get("end_date"),
        "uploaded_at": record.get("uploaded_at") or datetime.utcnow().isoformat(),
        "source": record.get("source"),
        "symbol": record.get("symbol"),
        "interval": record.get("interval"),
    }


def _rehydrate_dataset(record: dict) -> dict:
    """Rebuild a missing dataset from its persisted locator and warm the cache.

    This is the whole point of the registry: if the process restarts, a durable
    `dataset_id` should still know how to find its own bars again.
    """
    locator = record.get("locator") or {}
    source = record.get("source")
    dataset_id = record["dataset_id"]

    if source == "timescaledb":
        from services.db import get_ohlcv

        df = get_ohlcv(
            symbol=locator["symbol"],
            interval=locator.get("interval") or record.get("interval") or "1min",
            start_date=locator.get("start_date"),
            end_date=locator.get("end_date"),
        )
        if df.empty:
            raise KeyError(f"Dataset '{dataset_id}' no longer has any source bars in TimescaleDB.")
        df.index.name = "date"
        _store_dataset(
            df,
            name=record["name"],
            source=source,
            symbol=record.get("symbol"),
            interval=record.get("interval"),
            dataset_id=dataset_id,
            locator=locator,
            persist=False,
        )
        return _store()[dataset_id]

    if source == "databento":
        df, label, interval = _load_parquet_frame(
            symbol=locator.get("symbol") or record.get("symbol") or "",
            interval=locator.get("interval") or record.get("interval") or "1min",
            start_date=locator.get("start_date"),
            end_date=locator.get("end_date"),
        )
        _store_dataset(
            df,
            name=record["name"] or f"{label} {interval} (Databento)",
            source=source,
            symbol=record.get("symbol") or label,
            interval=interval,
            dataset_id=dataset_id,
            locator=locator,
            persist=False,
        )
        return _store()[dataset_id]

    if source == "synthetic":
        df = _build_sample_frame(
            bars=int(locator["bars"]),
            interval=locator.get("interval") or record.get("interval") or "1min",
            base_price=float(locator["base_price"]),
            seed=int(locator["seed"]),
        )
        _store_dataset(
            df,
            name=record["name"],
            source=source,
            interval=record.get("interval"),
            dataset_id=dataset_id,
            locator=locator,
            persist=False,
        )
        return _store()[dataset_id]

    raise RuntimeError(
        f"Dataset '{dataset_id}' is persisted as '{source}', but rebuild support isn't wired in yet."
    )

def get_dataset(dataset_id: str) -> dict:
    """Look up a dataset by ID and return the full store entry (info + df + arrays).
 
    Raises KeyError if the ID doesn't exist — callers (routers) catch that and return 404.
    """
    if not dataset_id or not isinstance(dataset_id, str):
        raise ValueError("'dataset_id' must be a non-empty string.")
    store = _store()
    if dataset_id in store:
        return store[dataset_id]

    record = _get_persisted_dataset_record(dataset_id)
    if record is None:
        raise KeyError(f"Dataset '{dataset_id}' not found.")

    if not record.get("is_rebuildable"):
        raise RuntimeError(
            f"Dataset '{dataset_id}' exists in the registry but can't be rebuilt after restart yet."
        )

    return _rehydrate_dataset(record)


def get_dataset_info(dataset_id: str) -> dict:
    """Fetch dataset metadata even if the hot DataFrame cache is cold."""
    if not dataset_id or not isinstance(dataset_id, str):
        raise ValueError("'dataset_id' must be a non-empty string.")

    store = _store()
    if dataset_id in store:
        return store[dataset_id]["info"]

    record = _get_persisted_dataset_record(dataset_id)
    if record is None:
        raise KeyError(f"Dataset '{dataset_id}' not found.")

    return _dataset_info_from_record(record)


def list_datasets() -> list[dict]:
    """List memory-backed datasets plus any persisted registry rows."""
    datasets = {info["dataset_id"]: info for info in [v["info"] for v in _store().values()]}

    persisted = _list_persisted_datasets()
    for record in persisted:
        datasets.setdefault(record["dataset_id"], _dataset_info_from_record(record))

    return list(datasets.values())

def load_from_db(
    symbol: str,
    interval: str = "15min",
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Load OHLCV bars from TimescaleDB and register a clean dataset.

    Raises ValueError if the query comes back empty, or RuntimeError if the DB
    isn’t configured (propagated from the pool init).
    """
    from services.db import get_ohlcv, get_symbol_info

    interval = normalise_interval(interval)
    symbol_info = get_symbol_info(symbol.upper())

    df = get_ohlcv(
        symbol=symbol.upper(),
        interval=interval,
        start_date=start_date,
        end_date=end_date,
    )

    if df.empty:
        raise ValueError(
            f"No data found for symbol '{symbol}' "
            f"({start_date or 'start'} → {end_date or 'end'})."
        )
    # Rename the 'ts' index to 'date' so downstream code 
    # sees  same column name it gets from every other loader.
    df.index.name = "date"

    name = f"{symbol.upper()} {interval} (TimescaleDB)"
    return _store_dataset(
        df,
        name=name,
        source="timescaledb",
        symbol=symbol.upper(),
        interval=interval,
        tick_size=(symbol_info or {}).get("tick_size"),
        tick_value=(symbol_info or {}).get("tick_value"),
        locator={
            "source": "timescaledb",
            "symbol": symbol.upper(),
            "interval": interval,
            "start_date": start_date,
            "end_date": end_date,
        },
    )
