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
- New entries are restricted to bars fully inside the session whose close
  precedes the entry cutoff. No new signal is sent on the final session bar.
  Each completed-bar signal fills at the next available bar's open using the
  existing execution/slippage model.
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

Date ranges are in UTC. Give a full time when the exact end matters: a bare end
date includes that whole day for parquet and candle requests, but stops at
midnight for database queries. Saved datasets rebuild from their saved dates, so
changing this would change old datasets.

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
| `mixed` | Some match each way | Stops |
| `unknown` | Bars differ, are missing, or are not in the archive | Stops |

If one symbol is unsafe, nothing changes for any symbol. Verified symbols are
recorded in `bar_time_checks`, so later imports skip the full comparison unless
something else has changed the bars. To check without writing anything, run this
from `backend/`:

```bash
./venv/bin/python db/migrate_parquet_to_pg.py --dry-run
```

`npm run bootstrap` stops for the same reasons. The database is still running
when it does. If there are no parquet files, it checks nothing.

An update fetch resumes from the archive. Without one, it uses the database only
if its bar times are verified, so it never pays for data based on a bad time.

### Repairing a shifted database

A stopped import does not mean you should replace the data. Only replace a symbol
after the steps below, and never when the result is `unknown` until you know why.

1. **Stop everything that writes.** Pause paper sessions and stop the paper and
   research workers, imports and fetches. Note each symbol's bar count, date
   range and gaps, plus the paper sessions and campaigns that used it.
2. **Make sure you can go back.** Back up the database and the parquet archive.
   Restore the database backup somewhere else and check that it works.
3. **Rehearse on that copy.** Point `DATABASE_URL` at it and run
   `db/migrate_parquet_to_pg.py --replace --symbols MNQ`, naming only the
   affected symbols. This deletes and reloads all of their bars. It refuses if
   the archive lacks any stored bar.
4. **Check the copy.** Compare counts, missing minutes and prices with the
   archive. Check the 09:30 New York open in winter and summer, the weekends
   when clocks change, and where the next fetch would start.
5. **Repeat on the real database**, then restart the backend and workers to clear
   loaded data. All symbols are saved together. If the command fails, nothing
   has changed. To undo a finished replacement, restore the backup.
6. **Treat older results as unverified.** Keep them, but start new backtests,
   experiments, campaigns and paper sessions. Do not resume a paper session from
   an old position in the data, and do not reuse a holdout that was already
   opened as new evidence.

Older backtests loaded from parquet instead of the database were always shifted.

### Still open

Daily and weekly bars are cut at midnight UTC, not at the 18:00 New York start of
the trading day. The session strategies use fixed hours and do not know about
holidays or early closes.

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
