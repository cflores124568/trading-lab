# Opening Range Breakout and VWAP Mean Reversion

These are completed-bar entry strategies available in Experiments and New
Backtest. They share the existing Python signal pipeline and single/batch
execution engine. Deterministic Alpha Lab searches use the same strategy
catalog; the agentic hypothesis allowlist is unchanged.

## Session contract

- Default entry session: 09:30–16:00 in `America/New_York`, with daylight saving
  handled by timezone conversion. Times are editable numeric HHMM values:
  `930` means 09:30 and `1600` means 16:00.
- Aware input timestamps are converted to New York. Session strategies interpret
  naive timestamps as UTC. CSV imports should use UTC or explicit offsets.
  See [stored bar times](#stored-bar-times).
- Timestamps label bar starts. These strategies accept whole-minute intraday
  bars of at most one hour, aligned with the configured session start.
  Daily/weekly bars are unsupported.
- [New York stock market hours](../backend/market_hours.py) decide each day's
  session, as in AI replay. There are no entries on stock market holidays, even
  though futures trade for part of most of them. On an early close, usually 13:00,
  the session ends then. On regular days the entry cutoff you set applies, even
  after 16:00. This applies to every symbol, including gold. A custom
  session that never touches 09:30–16:00 keeps its own hours.
- New entries are restricted to bars fully inside the session whose close
  precedes the entry cutoff. No new signal is sent on the final session bar.
  Each completed-bar signal fills at the next available bar's open using the
  existing execution/slippage model. If bars are missing and that open is past the
  end of the session, the entry expires. It still closes an opposite position.
- Entry cutoff does **not** close an existing position. Both strategies use
  the existing bracket exits, opposite entry signals, and dataset-end close.
  Without brackets, positions can remain open overnight. VWAP is **not** an
  automatic take-profit exit. No additional exit mode was added to the kernel.

## Stored bar times

The [Databento archive](../backend/fetch_databento.py) keeps New York wall time
without a timezone. The parquet loader, the
[database import](../backend/db/migrate_parquet_to_pg.py) and the fetch script
share [one reader](../backend/bar_times.py) that converts it to UTC and refuses
other formats. [AI replay](../backend/agent_sessions.py) reads the same file as
New York time. App database connections always use UTC.
[Tests](../backend/test_market_timestamps.py) check that one bar means the same
moment on every path, in winter and summer.

A date range picks candles by their start time, in UTC, and every candle is whole.
If a range ends at 14:30, the 15-minute candle that starts at 14:30 is included
through 14:44. A bare end date includes the whole UTC day for parquet, database
and paper candle reads. Include a time for an exact inclusive cutoff. Omit
`interval` on the dataset candle endpoint to read stored bars. An explicit
`1min` request requires known one-minute bars.

VWAP depends on its starting point. The generic indicator resets at midnight
on the UTC index. The chart resets at 18:00 New York. ORB and VWAP mean
reversion start at the configured session open and need that opening bar.
AI cash replay starts fresh at the cash open. Compare values only when both
the starting point and the input bars match.

Daily and weekly candles follow the futures trading day, 18:00 to 17:00 New York,
and are labeled with the date it ends on. Sunday evening belongs to Monday and to
the new week. The first and last daily candles can still be partial if the data
itself starts or stops during that day.

Larger candles can only be built from bars that fit whole inside them. A four-hour
bar can hold prices from two trading days, so a dataset loaded at four hours cannot
be turned into daily candles. The request is refused; load the data at the size you
need instead. A CSV upload can state its bar size with `?interval=5min`. Without
one, its bars can be read as stored but not combined. Upload times with an offset
are converted to UTC, and times without one are read as UTC. Daily rows should be
dated by the trading day they end on; rows dated on a weekend can't form weeks.

Daily and weekly runs made before this rule used midnight UTC. Their dates can now
load different minutes, so repeat older runs and Alpha Lab campaigns before
comparing them with new ones. The same goes for ORB and VWAP runs that include
holidays, early closes or missing bars near the end of a session. With a cooldown,
dropping one entry can also change later days.

### Checking an older database

Earlier versions of the import wrote New York times without an offset. What they
became depended on the database timezone at the time. In a database set to UTC,
bars ended up four or five hours early. In one set to New York they were right.
The current setting does not prove what it was then.

The import compares every stored bar with the archive before adding to it:

| Result | Meaning | Import |
| --- | --- | --- |
| `empty` | No stored bars | Loads the archive |
| `utc` | Every bar matches the archive at the right time | Adds newer bars |
| `shifted` | Every bar matches four or five hours early | Stops |
| `gaps` | Every bar is right, but the archive has bars in between that are missing here | Stops |
| `mixed` | Some match each way | Stops |
| `unknown` | Some bars match neither way, or there are too few to tell | Stops |

If one symbol is unsafe, nothing changes for any symbol. An import without
`--symbols`, including `npm run bootstrap`, checks only symbols that have a local
parquet file. If you name symbols, each one needs a file.

Verified symbols are recorded in `bar_time_checks`, so later imports skip the full
comparison. This assumes only the import writes to `ohlcv_1m`. A changed bar count
or date range cancels the record, but an edit that keeps both goes unnoticed. To
compare every bar again without writing anything, run this from `backend/`:

```bash
./venv/bin/python db/migrate_parquet_to_pg.py --verify
```

It checks times and values, not that the archive itself is complete. Run it after
any manual change or restore. If `npm run bootstrap` stops because of
the import, the database itself is still running.

An update fetch resumes from the archive. Without one, it uses the database only
if its bars are recorded as verified. If it cannot read the database, it stops
instead of choosing a default range. Always check the price before fetching.

### Repairing a database

**Gaps:** `--replace --symbols MNQ` reloads a symbol from the archive. It runs only
if every stored bar would keep its time, prices and volume, so it can add missing
bars but never move, change or drop one. Back up the database first.

**Shifted, mixed or unknown bars:** there is no automatic repair. Even `shifted`
is only a diagnosis. A correct bar can hide among shifted ones if a later bar has
the same values, and comparing with the same archive cannot reveal it. Build a
corrected copy and keep the original:

1. **Stop everything that writes.** Pause paper sessions, leave pending approvals
   and campaigns alone, and stop the workers, imports and fetches. Back up the
   database and the parquet archive, and check that the backup restores.
2. **Load the archive into a new, empty database.** Create it with
   [`schema.sql`](../backend/db/schema.sql), point `DATABASE_URL` at it, and check
   the `Database` line the import prints. Then run the import without `--replace`.
3. **Account for every original bar.** Compare counts, dates and gaps for each
   symbol, allowing for the shift. Explain every difference using something other
   than this archive, such as import records or a fresh copy of the source data.
   Check the 09:30 New York open in winter and summer, and the weekends when
   clocks change.
4. **Decide what to do with the original.** Moving the corrected bars into it is a
   separate step that needs its own review. Keep the backup afterwards. Restart
   the backend and workers, and load datasets again. The hourly view `ohlcv_1h`
   refreshes only the last 90 days by itself. The app does not read it, but if you
   do, run `CALL refresh_continuous_aggregate('ohlcv_1h', NULL, NULL);`.
5. **Treat older results as unverified.** Keep them, but start new backtests,
   experiments, campaigns and paper sessions. Do not resume a paper session from
   an old position in the data, and do not reuse a holdout that was already
   opened as new evidence.

Older backtests loaded from parquet through the app were always shifted. AI replay
reads the archive as New York time and was not.

### Still open

Nothing yet tells a scheduled market break apart from missing data. Four-hour candles are aligned to UTC, so one of them spans the daily break.

## ORB (`orb`)

Parameters:

| Key | Default | Meaning |
| --- | --- | --- |
| `opening_range_minutes` | 15 | Duration from the session start |
| `breakout_buffer_percent` | 0 | Percentage buffer outside the range |
| `session_start` | 930 | New York session start, HHMM |
| `session_end` | 1600 | New York entry cutoff, HHMM |

The range is the highest high and lowest low of the **complete** opening
window. Its duration must be a multiple of the source bar interval: a
15-minute window supports 1-, 5-, and 15-minute bars. Bars crossing the opening
boundary are rejected rather than incorporating post-window prices.

After the opening window closes, a close crossing above
`range_high * (1 + buffer / 100)` generates a long entry. Crossing below
`range_low * (1 - buffer / 100)` generates a short entry. Staying outside the
range does not repeat the signal; returning inside and breaking out again can
generate another entry. There is no one-trade-per-day limit.

Missing opening bars, including a dataset slice beginning after session open,
disable ORB entries for that day. Levels reset for each New York day and are
not exposed before the opening window finishes.

## VWAP mean reversion (`vwap_mean_reversion`)

Parameters:

| Key | Default | Meaning |
| --- | --- | --- |
| `entry_deviation_percent` | 0.1 | Percentage distance from session VWAP |
| `warmup_minutes` | 15 | Minimum elapsed session time before entries |
| `session_start` | 930 | New York VWAP reset/entry session start, HHMM |
| `session_end` | 1600 | New York entry cutoff, HHMM |

VWAP uses cumulative `(high + low + close) / 3 * volume` divided by cumulative
volume, using only bars inside the configured session. Overnight volume and
previous sessions do not contribute. A session beginning after the configured
open is skipped because its earlier volume cannot be reconstructed; zero
cumulative volume produces no entry.

Once warmup completes, entering the lower distance band generates a long;
entering the upper band generates a short. If price is already stretched on
the first eligible bar, it may generate an entry there. Staying in the same
band does not repeat entries. This is a fade entry model, not a crossover at
VWAP and not an automatic close at VWAP.

Both strategies support the existing trend EMA, minimum ATR percentage, and
cooldown filters. ORB also supports VWAP alignment. That filter is excluded
from the VWAP mean-reversion settings and rejected if enabled through the API,
because requiring a long above VWAP would block the lower-band fade.

Experiment fields still accept comma-separated values, for example
`opening_range_minutes: 15, 30` or `entry_deviation_percent: 0.1, 0.2, 0.3`.
Frontend validation checks all session/range combinations before a run.

## Focused verification

From `backend/`:

```sh
./venv/bin/python -m unittest test_session_strategies test_strategy_filters test_strategy_rsi test_backtest_service test_experiment_batch -q
```

The session tests cover opening-range completion, missing bars, both entry
directions, buffers, custom hours, daylight saving, per-session VWAP resets,
volume weighting, zero volume, warmup, future-bar invariance, invalid settings,
and parity between single backtests and batched experiments.
