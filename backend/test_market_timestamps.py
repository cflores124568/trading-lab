"""One archive bar must mean the same moment in every tool.

fetch_databento.py stores New York wall time without a timezone. The rest of
the backend reads timestamps without a timezone as UTC. PostgreSQL cases need
an explicit PAPER_FENCING_TEST_DSN and create their own database.
"""

from contextlib import closing, redirect_stdout
from datetime import date, datetime, time, timedelta
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from agent_sessions import mnq_session
from db import migrate_parquet_to_pg as migration
import fetch_databento
from routers.data import router as data_router
from schemas import BacktestRequest, Strategy
from services import data_loader, db
from services.backtest_service import build_backtest_result
from services.indicators import add_all_indicators
from services.research_repo import list_research_bar_timestamps
from services.strategy import generate_signals

WINTER, SUMMER = date(2023, 1, 3), date(2023, 7, 5)
OPENS = {WINTER: "2023-01-03T14:30:00", SUMMER: "2023-07-05T13:30:00"}


INTERVALS = ("1min", "5min", "10min", "15min", "30min", "1h", "4h", "1d", "1w")


def archive_rows(day, first=time(9, 30), count=390):
    """Flat for the 15-minute opening range, then a breakout."""
    start = datetime.combine(day, first)
    for i in range(count):
        price = (100 if i < 15 else 102) * 10**9
        yield dict(ts_event=start + timedelta(minutes=i), open=price, high=price + 10**9,
                   low=price - 10**9, close=price, volume=i + 1, symbol="MNQ.c.0")


def trading_days(*days):
    """A few bars per trading day, including its first and last minute and midnight UTC."""
    price = 100
    for day in days:
        evening = datetime.combine(day - timedelta(days=1), time(18))
        for minutes in (0, 1, 59, 119, 120, 180, 930, 931, 1200, 1379):  # 18:00 to 16:59
            price += 1
            yield dict(ts_event=evening + timedelta(minutes=minutes), open=price * 10**9, high=(price + 2) * 10**9,
                       low=(price - 2) * 10**9, close=(price + 1) * 10**9, volume=price, symbol="MNQ.c.0")


# Two weeks around each 2023 clock change, plus an ordinary summer week.
CLOCK_CHANGE_DAYS = [date(2023, month, day) for month, days in (
    (3, (9, 10, 13, 14)), (7, (5, 6, 7, 10)), (11, (2, 3, 6, 7))) for day in days]


def orb_signals(df):
    df = df.copy()
    df.attrs["bar_interval"] = "1min"
    result = generate_signals(add_all_indicators(df, {}, strategy_type="orb"), "orb", {})
    return result[result.signal != 0]


class ArchiveCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "MNQ_c_0.parquet"
        self.write(*archive_rows(WINTER), *archive_rows(SUMMER))
        for target, name in ((data_loader, "_PARQUET_DIR"), (migration, "PARQUET_DIR"), (fetch_databento, "DATA_DIR")):
            patcher = patch.object(target, name, self.folder)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, *rows):
        pq.write_table(pa.Table.from_pylist(list(rows)), self.path)


class ArchiveClockTests(ArchiveCase):
    def test_parquet_loader_agrees_with_ai_replay(self):
        for day, opening in OPENS.items():
            with self.subTest(day=day):
                df, _, _ = data_loader._load_parquet_frame("MNQ", start_date=str(day), end_date=str(day))
                self.assertEqual(df.index[0], pd.Timestamp(opening, tz="UTC"))
                replay = [event.minute for event in mnq_session(day, self.path)]
                self.assertEqual(list(df.index), [bar.start for bar in replay])
                self.assertEqual(list(df.close), [bar.close for bar in replay])

    def test_opening_range_breakout_fires_at_the_same_new_york_time(self):
        for day in OPENS:
            with self.subTest(day=day):
                df, _, _ = data_loader._load_parquet_frame("MNQ", start_date=str(day), end_date=str(day))
                signal, = orb_signals(df).index.tz_convert("America/New_York")
                self.assertEqual(signal.time(), time(9, 45))

    def load(self, **dates):
        # Memory only: never register test data in a configured database.
        with patch.object(data_loader, "_persist_dataset_info"):
            info = data_loader.load_parquet("MNQ", **dates)
        self.addCleanup(data_loader._store().pop, info["dataset_id"], None)
        return info

    def test_archive_listing_reports_utc(self):
        info, = data_loader.list_parquet_symbols()
        self.assertEqual(info["start_date"], "2023-01-03T14:30:00+00:00")
        self.assertEqual(info["end_date"], "2023-07-05T19:59:00+00:00")

    def test_weekend_clock_changes_use_the_right_offset_on_each_side(self):
        # Futures close Friday and reopen Sunday at 18:00, after both clock changes.
        for friday, sunday, hours in ((date(2023, 3, 10), date(2023, 3, 12), 48), (date(2023, 11, 3), date(2023, 11, 5), 50)):
            with self.subTest(sunday=sunday):
                self.write(*archive_rows(friday, time(16, 59), 1), *archive_rows(sunday, time(18), 1))
                df, _, _ = data_loader._load_parquet_frame("MNQ")
                self.assertEqual(df.index[1] - df.index[0], timedelta(hours=hours, minutes=1))

    def test_fetch_resumes_one_minute_after_the_last_archive_bar(self):
        self.assertEqual(fetch_databento.get_last_stored_ts_parquet("MNQ.c.0"), "2023-07-05T20:00:00")
        with patch.object(fetch_databento, "get_last_stored_ts_db", side_effect=AssertionError("archive comes first")):
            self.assertEqual(fetch_databento.resolve_incremental_start("MNQ.c.0", "auto"), ("2023-07-05T20:00:00", "parquet"))

    def test_listed_dates_load_and_slice_the_same_bars_in_any_format(self):
        listed, = data_loader.list_parquet_symbols()
        ranges = [
            (listed["start_date"], listed["end_date"], 780),
            ("2023-07-05T13:30:00Z", "2023-07-05T13:39:00Z", 10),
            ("2023-07-05T09:30:00-04:00", "2023-07-05T09:39:00-04:00", 10),
            ("2023-07-05T13:30:00", "2023-07-05T13:39:00", 10),
            ("2023-07-05", "2023-07-05", 390),
        ]
        whole = self.load()
        for start, end, bars in ranges:
            with self.subTest(start=start):
                info = self.load(start_date=start, end_date=end)
                self.assertEqual(info["rows"], bars)
                candles = data_loader.get_candles(whole["dataset_id"], start_date=start, end_date=end)
                self.assertEqual(candles, data_loader.get_candles(info["dataset_id"]))
                self.assertEqual(pd.Timestamp(info["start_date"]).timestamp(), candles[0]["time"])

    def test_trade_times_carry_an_offset_and_land_on_their_candle(self):
        info = self.load()
        result = build_backtest_result(data_loader.get_dataset(info["dataset_id"]), BacktestRequest(
            dataset_id=info["dataset_id"], strategy=Strategy(type="orb", params={}), prop_firm_rules={"name": "Test Firm"},
            start_date="2023-07-05T13:30:00+00:00", end_date="2023-07-05T19:59:00+00:00"))
        trade, = result["trades"]
        entry = pd.Timestamp(trade["entry_time"])
        self.assertIsNotNone(entry.tzinfo)
        self.assertEqual(entry.tz_convert("America/New_York").time(), time(9, 46))
        self.assertIn(entry.timestamp(), [c["time"] for c in data_loader.get_candles(info["dataset_id"])])

    def test_daily_candles_run_from_6pm_to_5pm_new_york(self):
        rows = list(trading_days(*CLOCK_CHANGE_DAYS))
        self.write(*rows)
        df, _, _ = data_loader._load_parquet_frame("MNQ", "1d")
        self.assertEqual(list(df.index), [pd.Timestamp(day, tz="UTC") for day in CLOCK_CHANGE_DAYS])
        for n, candle in enumerate(df.itertuples()):
            day = rows[n * 10:n * 10 + 10]
            self.assertEqual((candle.open, candle.close, candle.volume),
                             (day[0]["open"] / 1e9, day[-1]["close"] / 1e9, sum(row["volume"] for row in day)))

    def test_sunday_evening_starts_the_new_week(self):
        self.write(*trading_days(*CLOCK_CHANGE_DAYS))
        df, _, _ = data_loader._load_parquet_frame("MNQ", "1w")
        weeks = ["2023-03-06", "2023-03-13", "2023-07-03", "2023-07-10", "2023-10-30", "2023-11-06"]
        self.assertEqual(list(df.index), [pd.Timestamp(week, tz="UTC") for week in weeks])
        self.assertEqual(df.volume.sum(), sum(row["volume"] for row in trading_days(*CLOCK_CHANGE_DAYS)))

    def test_date_ranges_never_cut_a_candle_short(self):
        self.write(*trading_days(*CLOCK_CHANGE_DAYS))
        whole = self.load()
        for interval in ("5min", "1h", "4h", "1d", "1w"):
            every, _, _ = data_loader._load_parquet_frame("MNQ", interval)
            start, end = every.index[1].isoformat(), every.index[-2].isoformat()
            with self.subTest(interval=interval):
                df, _, _ = data_loader._load_parquet_frame("MNQ", interval, start_date=start, end_date=end)
                pd.testing.assert_frame_equal(df, every.iloc[1:-1], check_freq=False)
                candles = data_loader.get_candles(whole["dataset_id"], interval, start_date=start, end_date=end)
                self.assertEqual([c["close"] for c in candles], list(df.close))

    def test_larger_bars_become_the_same_candles_as_minutes_or_are_refused(self):
        self.write(*trading_days(*CLOCK_CHANGE_DAYS), *archive_rows(date(2023, 7, 11)))
        minutes = self.load()["dataset_id"]
        # Built from its own bars, each of these would mix two candles.
        refused = {("10min", "15min"), ("4h", "1d"), ("4h", "1w"), ("1w", "1d")}
        for n, source in enumerate(INTERVALS):
            stored = self.load(interval=source)["dataset_id"]
            for m, target in enumerate(INTERVALS[1:], 1):
                with self.subTest(source=source, target=target):
                    if (source, target) in refused or m < n:
                        with self.assertRaisesRegex(ValueError, f"Load the data at {target}"):
                            data_loader.get_candles(stored, target)
                    else:
                        self.assertEqual(data_loader.get_candles(stored, target), data_loader.get_candles(minutes, target))
            # Backtest replay asks for no interval and gets the bars as stored.
            self.assertEqual(data_loader.get_candles(stored), data_loader.get_candles(minutes, source))

    def test_a_four_hour_bar_never_moves_the_next_session_into_today(self):
        for day, utc_open in ((date(2023, 7, 11), 22), (date(2023, 1, 10), 23)):  # Summer and winter 18:00 opens.
            with self.subTest(day=day):
                close, reopen = datetime.combine(day, time(16, 59)), datetime.combine(day, time(18))
                self.write(*({**next(archive_rows(day)), "ts_event": at, "close": price * 10**9, "high": 200 * 10**9}
                             for at, price in ((close, 1), (reopen, 99), (reopen + timedelta(hours=2), 50))))
                minutes, stored = self.load()["dataset_id"], self.load(interval="4h")["dataset_id"]
                self.assertEqual(data_loader.get_dataset(minutes)["df"].index[1].hour, utc_open)
                self.assertEqual([c["close"] for c in data_loader.get_candles(minutes, "1d")], [1, 50])
                with self.assertRaisesRegex(ValueError, "Load the data at 1d"):
                    data_loader.get_candles(stored, "1d", end_date=str(day))

    def upload(self, *times, interval=None):
        rows = "".join(f"{at},1,1,1,1,1\n" for at in times)
        with patch.object(data_loader, "_persist_dataset_info"):
            info = data_loader.load_csv(f"date,open,high,low,close,volume\n{rows}".encode(), "test.csv", interval)
        self.addCleanup(data_loader._store().pop, info["dataset_id"], None)
        return info["dataset_id"]

    def test_uploads_are_combined_only_when_their_bar_size_is_known(self):
        # Gaps between rows say nothing about how long each bar is.
        for source, target, times in (
            ("4h", "1d", ["2023-07-11 20:00", "2023-07-12 20:00"]), ("4h", "1d", ["2023-01-10 20:00"]),
            ("10m", "15m", ["2023-07-11 14:10"]), ("1w", "1d", ["2023-07-10"]),
            # Bars that run a moment past the boundary, and a daily bar that isn't a trading date.
            ("5m", "15m", ["2023-07-11 14:10:30"]), ("1m", "5m", ["2023-07-11 14:04:00.000001"]),
            ("1h", "1d", ["2023-07-11 21:00:01"]), ("1h", "1d", ["2023-01-10 22:00:30"]),
            ("1d", "1w", ["2023-07-09", "2023-07-10"]),
        ):
            for interval in (None, source):
                with self.subTest(source=source, times=times, interval=interval):
                    dataset = self.upload(*times, interval=interval)
                    self.assertEqual(len(data_loader.get_candles(dataset)), len(times))
                    with self.assertRaisesRegex(ValueError, "mixing prices" if interval else "bar size"):
                        data_loader.get_candles(dataset, target)
        for source, target, times, bars in (
            ("5m", "5m", ["2023-07-11 14:00", "2023-07-11 14:10"], 2),  # The 14:05 bar is missing.
            ("5m", "15m", ["2023-07-11 14:00", "2023-07-11 14:10"], 1),
            ("1m", "1d", ["2023-07-11 21:59", "2023-07-11 22:00"], 2),
            ("5m", "15m", ["2023-07-11 14:09:30"], 1),
            ("1h", "1d", ["2023-07-11 20:59:59"], 1),
            ("1d", "1w", ["2023-07-10", "2023-07-12"], 1),
        ):
            with self.subTest(source=source, target=target):
                self.assertEqual(len(data_loader.get_candles(self.upload(*times, interval=source), target)), bars)
        with self.assertRaisesRegex(ValueError, "closer together"):
            self.upload("2023-07-11 14:00", "2023-07-11 14:05", interval="4h")
        with self.assertRaisesRegex(ValueError, "interval"):
            self.upload("2023-07-11 14:00", interval="7m")

    def test_uploads_with_an_offset_build_the_same_candles_as_utc(self):
        starts = pd.date_range("2023-03-10 14:00", "2023-03-13 03:59", freq="1min", tz="UTC")[::7]
        zones = {name: [at.isoformat() for at in starts.tz_convert(name)]
                 for name in ("UTC", "Etc/GMT+5", "Asia/Kathmandu", "America/New_York")}  # The last changes offset.
        zones["none"] = [at.isoformat() for at in starts.tz_localize(None)]
        whole = {name: self.upload(*times, interval="1m") for name, times in zones.items()}
        for interval in INTERVALS:
            expected = data_loader.get_candles(whole["UTC"], interval)
            for name, dataset in whole.items():
                with self.subTest(interval=interval, zone=name):
                    self.assertEqual(data_loader.get_candles(dataset, interval), expected)
        self.assertEqual([c["time"] % 14400 for c in data_loader.get_candles(whole["Asia/Kathmandu"], "4h")][0], 0)
        with self.assertRaisesRegex(ValueError, "mixing prices"):
            data_loader.get_candles(self.upload("2023-01-10 18:30-05:00", interval="1h"), "4h")
        monday, = data_loader.get_candles(self.upload("2023-07-09 18:00-04:00", interval="1d"), "1w")
        self.assertEqual(monday["time"], pd.Timestamp("2023-07-10", tz="UTC").timestamp())

    def test_upload_route_keeps_the_stated_bar_size(self):
        app = FastAPI()
        app.include_router(data_router)
        client, body = TestClient(app), b"date,open,high,low,close,volume\n2023-07-11 14:00,1,1,1,1,1\n"
        for query, interval in (("", None), ("?interval=4h", "4h")):
            with patch.object(data_loader, "_persist_dataset_info"):
                response = client.post("/upload" + query, files={"file": ("test.csv", body)})
            self.assertEqual(response.status_code, 200, response.text)
            dataset = response.json()["dataset_id"]
            self.addCleanup(data_loader._store().pop, dataset, None)
            self.assertEqual(data_loader._store()[dataset]["info"].get("interval"), interval)
            self.assertEqual(client.get(f"/{dataset}/candles").status_code, 200)
            self.assertEqual(client.get(f"/{dataset}/candles?interval=5min").status_code, 400)

    def test_unsupported_archives_are_refused_by_every_reader(self):
        bar = next(archive_rows(WINTER))
        no_name = {("date" if k == "ts_event" else k): v for k, v in bar.items()}
        for rows in ([no_name], [{**bar, "ts_event": "2023-01-03 09:30"}],
                     [{**bar, "ts_event": datetime(2023, 3, 12, 2, 30)}], [{**bar, "ts_event": datetime(2023, 11, 5, 1, 30)}],
                     [{**bar, "ts_event": datetime(2023, 7, 11, 10, 4, 30)}]):
            self.write(*rows)
            for name, read in (("loader", lambda: data_loader._load_parquet_frame("MNQ")),
                               ("import", lambda: migration.load_parquet(self.path, "MNQ"))):
                with self.subTest(rows=rows, reader=name), self.assertRaises(ValueError):
                    read()

    def test_aware_archive_reads_the_same_everywhere(self):
        row = next(archive_rows(SUMMER))
        self.write({**row, "ts_event": pd.Timestamp("2023-07-05T13:30Z").to_pydatetime()})
        opening = pd.Timestamp(OPENS[SUMMER], tz="UTC")
        self.assertEqual(data_loader._load_parquet_frame("MNQ")[0].index[0], opening)
        self.assertEqual(migration.load_parquet(self.path, "MNQ").ts[0], opening)
        self.assertEqual(fetch_databento.get_last_stored_ts_parquet("MNQ.c.0"), "2023-07-05T13:31:00")


class PaidFetchTests(ArchiveCase):
    """Problems must surface before Databento is asked for billable data."""

    def fetch(self, *times):
        """Run the real save path. The mocked provider returns one bar per New York time."""
        bars = pd.DataFrame(
            {"open": 10**11, "high": 10**11, "low": 10**11, "close": 10**11, "volume": 7, "symbol": "MNQ.c.0"},
            index=pd.DatetimeIndex(times, tz="America/New_York", name="ts_event"))
        client = MagicMock()
        client.metadata.get_cost.return_value = 1.0
        client.timeseries.get_range.return_value.to_df.return_value = bars
        with redirect_stdout(io.StringIO()):
            try:
                fetch_databento.fetch_and_save(client, ["MNQ.c.0"], "2023-07-05", "2023-07-06")
            finally:
                self.billable = client.timeseries.get_range.called

    def test_new_bars_are_appended_and_read_back_in_utc(self):
        self.fetch("2023-07-05 15:59", "2023-07-05 16:00")
        self.assertTrue(self.billable)
        df, _, _ = data_loader._load_parquet_frame("MNQ")
        self.assertEqual((len(df), df.index[-1]), (781, pd.Timestamp("2023-07-05T20:00Z")))

    def test_category_symbols_can_be_appended_to(self):
        frame = pd.DataFrame(archive_rows(SUMMER)).astype({"symbol": "category"})
        frame.to_parquet(self.path, index=False)
        self.fetch("2023-07-05 16:00")
        self.assertEqual(len(pd.read_parquet(self.path)), 391)

    def test_archives_that_cannot_be_appended_to_stop_before_paying(self):
        bar = next(archive_rows(SUMMER))
        bad = {
            "timezone": {**bar, "ts_event": pd.Timestamp("2023-07-05T13:30Z").to_pydatetime()},
            "text time": {**bar, "ts_event": "2023-07-05 09:30"},
            "decimal prices": {**bar, "open": 100.0},
            "missing column": {k: v for k, v in bar.items() if k != "volume"},
            "repeated hour": {**bar, "ts_event": datetime(2023, 11, 5, 1, 30)},
            "numeric symbol": {**bar, "symbol": 123},
            "missing symbol": {**bar, "symbol": None},
            "another symbol": {**bar, "symbol": "ES.c.0"},
        }
        for name, row in bad.items():
            with self.subTest(name):
                self.write(row)
                before = self.path.read_bytes()
                with self.assertRaises(SystemExit):
                    self.fetch("2023-07-05 09:31")
                self.assertFalse(self.billable)
                self.assertEqual(self.path.read_bytes(), before)

    def test_unreachable_database_never_becomes_a_default_paid_range(self):
        self.path.unlink()
        for url in ("", "postgresql://nobody@127.0.0.1:1/none"):
            with self.subTest(url=url), patch.dict(os.environ, {"DATABASE_URL": url}), redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit):
                    fetch_databento.resolve_incremental_start("MNQ.c.0", "auto")
                # Ignoring the database has to be asked for.
                self.assertEqual(fetch_databento.resolve_incremental_start("MNQ.c.0", "parquet")[1], "fallback")


class ImportRequestTests(ArchiveCase):
    def test_every_requested_symbol_needs_an_archive_before_connecting(self):
        connect = patch.object(migration, "get_connection", side_effect=AssertionError("connected"))
        for symbols in (["MNQ", "ES"], ["ES"], ["TYPO"]):
            for options in ({"dry_run": True}, {"replace": True}, {"verify": True}, {}):
                with self.subTest(symbols=symbols, **options), connect, redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit) as stop:
                        migration.migrate(symbols, **{"dry_run": False, "replace": False, **options})
                    self.assertIn(symbols[-1], str(stop.exception))


class StoredBarCheckTests(ArchiveCase):
    """What the import may conclude from stored bars. No database needed."""

    def setUp(self):
        super().setUp()
        self.archive = migration.load_parquet(self.path, "MNQ")
        self.good = self.archive.set_index("ts")[migration.VALUE_COLUMNS]

    def relabel(self, bars, zone="UTC"):
        """Store New York times the way the old import did in a database set to zone."""
        wall = bars.index.tz_convert("America/New_York").tz_localize(None)
        return bars.set_axis(wall.tz_localize(zone).tz_convert("UTC"))

    def check(self, stored, archive=None):
        return migration.check_stored_bars(stored, self.archive if archive is None else archive)

    def test_states(self):
        good, shifted = self.good, self.relabel(self.good)
        revised = good.copy()
        revised.iloc[5, 0] += 1
        cases = {
            "nothing stored": (good.iloc[:0], "empty"),
            "correct": (good, "utc"),
            "old import, UTC database": (shifted, "shifted"),
            "old import, New York database": (self.relabel(good, "America/New_York"), "utc"),
            "old import, Los Angeles database": (self.relabel(good, "America/Los_Angeles"), "unknown"),
            "shifted history behind 500 correct bars": (pd.concat([shifted.iloc[:280], good.iloc[280:]]), "mixed"),
            "revised bar": (revised, "unknown"),
            "missing bar": (good.drop(good.index[5]), "gaps"),
            "too few to call shifted": (shifted.iloc[:10], "unknown"),
        }
        for name, (stored, state) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.check(stored).state, state)

    def test_archive_without_the_stored_history_proves_nothing_and_cannot_replace_it(self):
        tail = self.archive[self.archive.ts >= "2023-07-05"]
        for stored in (self.good, self.relabel(self.good), self.good.iloc[:390]):
            check = self.check(stored, tail)
            self.assertEqual((check.state, check.replaceable), ("unknown", False))

    def test_a_tie_is_unknown(self):
        # The same prices at 14:30 and 19:30 UTC fit both readings of the stored bar.
        bar = self.good.iloc[[0]]
        later = bar.index + timedelta(hours=5)
        archive = pd.concat([bar, bar.set_axis(later)]).rename_axis("ts").reset_index()
        self.assertEqual(self.check(bar, archive).state, "unknown")

    def test_one_coincidence_is_not_a_shift(self):
        # The 14:30 bar was revised after import and its old values reappear at 19:30.
        bar = self.good.iloc[[0]]
        archive = pd.concat([bar + 1, bar.set_axis(bar.index + timedelta(hours=5))]).rename_axis("ts").reset_index()
        self.assertEqual(self.check(bar, archive).state, "unknown")

    def test_replace_must_keep_every_stored_bar_at_its_time_and_values(self):
        # Bars run straight through, so a wrong reading of the time still lands on some bar.
        self.write(*archive_rows(WINTER, count=690))
        archive = migration.load_parquet(self.path, "MNQ")
        good = archive.set_index("ts")[migration.VALUE_COLUMNS]
        shifted = self.relabel(good.iloc[-390:])
        lost = pd.Timestamp("2023-01-03T22:50Z")
        self.assertIn(lost, good.index[-390:])
        without = archive[archive.ts != lost]
        self.assertTrue(shifted.index.isin(without.ts).all())  # the trap: every wrong time exists
        one_shifted = good.iloc[:300].copy()
        one_shifted.iloc[0] = good.iloc[300]  # the bar from five hours later sits at the open
        cases = {
            "shifted, complete archive": (shifted, archive, False),
            "correct, complete archive": (good, archive, True),
            "correct, but bars were missed": (good.drop(good.index[5]), archive, True),
            "nothing stored": (good.iloc[:0], archive, True),
            "shifted, archive lost one bar": (shifted, without, False),
            "correct, archive lost one bar": (good.iloc[-390:], without, False),
            "one shifted bar among correct ones": (one_shifted, archive, False),
            "both readings mixed": (pd.concat([shifted.iloc[:100], good.iloc[-100:]]), archive, False),
            "every value revised": (good + 1, archive, False),
        }
        for name, (stored, source, allowed) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.check(stored, source).replaceable, allowed)


@unittest.skipUnless(os.environ.get("PAPER_FENCING_TEST_DSN"), "requires isolated PAPER_FENCING_TEST_DSN")
class DatabaseClockTests(ArchiveCase):
    @classmethod
    def schema(cls):
        return ("CREATE TABLE ohlcv_1m (ts TIMESTAMPTZ NOT NULL, symbol TEXT NOT NULL, open FLOAT8, high FLOAT8,"
                " low FLOAT8, close FLOAT8, volume FLOAT8, UNIQUE (symbol, ts))")

    @classmethod
    def admin(cls, statement, dsn=None):
        import psycopg2

        with closing(psycopg2.connect(dsn or os.environ["PAPER_FENCING_TEST_DSN"])) as connection:
            connection.autocommit = True
            cursor = connection.cursor()
            cursor.execute(statement)
            return cursor.fetchall() if cursor.description else None

    @classmethod
    def setUpClass(cls):
        from psycopg2.extensions import make_dsn

        cls.dsn = {}
        schema = cls.schema()
        for zone in ("UTC", "America/New_York"):
            name = "market_time_" + uuid.uuid4().hex
            cls.admin(f"CREATE DATABASE {name} TEMPLATE template0")
            cls.addClassCleanup(cls.admin, f"DROP DATABASE {name} WITH (FORCE)")
            cls.admin(f"ALTER DATABASE {name} SET timezone = '{zone}'")
            cls.dsn[zone] = make_dsn(os.environ["PAPER_FENCING_TEST_DSN"], dbname=name)
            cls.admin(schema, cls.dsn[zone])

    def use(self, zone):
        """Point the app and the migration at one database, through the app's own pool."""
        env = patch.dict(os.environ, {"DATABASE_URL": self.dsn[zone]})
        pool = patch.object(db, "_pool", None)
        env.start(), pool.start()
        self.addCleanup(env.stop)
        self.addCleanup(pool.stop)
        self.addCleanup(lambda: db._pool and db._pool.closeall())
        self.sql("TRUNCATE ohlcv_1m")
        self.sql("DROP TABLE IF EXISTS bar_time_checks")

    def sql(self, statement, *params):
        with db._conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(statement, params)
                rows = cursor.fetchall() if cursor.description else None
            connection.commit()
        return rows

    def migrate(self, **options):
        with redirect_stdout(io.StringIO()) as output:
            migration.migrate(**{"symbols_filter": None, "dry_run": False, "replace": False, **options})
        return output.getvalue()

    def load_dump(self):
        return self.sql("SELECT * FROM ohlcv_1m ORDER BY symbol, ts")

    def shift(self):
        """Store the archive the way the old migration did: New York times labeled UTC."""
        for row in pq.read_table(self.path).to_pylist():
            prices = [row[k] / 1e9 for k in ("open", "high", "low", "close")]
            self.sql("INSERT INTO ohlcv_1m VALUES (%s, 'MNQ', %s, %s, %s, %s, %s)",
                     row["ts_event"].isoformat() + "+00:00", *prices, row["volume"])

    def test_database_bars_agree_with_ai_replay_in_any_database_timezone(self):
        for zone in self.dsn:
            with self.subTest(zone=zone):
                self.use(zone)
                self.migrate()
                df = db.get_ohlcv("MNQ")
                replay = [event.minute.start for day in OPENS for event in mnq_session(day, self.path)]
                self.assertEqual(int(df.index.isna().sum()), 0)
                self.assertEqual(list(df.index), replay)
                signals = orb_signals(df).index.tz_convert("America/New_York")
                self.assertEqual([s.time() for s in signals], [time(9, 45)] * 2)

    def test_date_filters_mean_utc_days_in_any_database_timezone(self):
        for zone in self.dsn:
            with self.subTest(zone=zone):
                self.use(zone)
                self.migrate()
                df = db.get_ohlcv("MNQ", start_date="2023-07-05T13:30:00", end_date="2023-07-05T13:31:00")
                self.assertEqual([t.isoformat() for t in df.index], ["2023-07-05T13:30:00+00:00", "2023-07-05T13:31:00+00:00"])

                day = "2023-07-05"
                whole = db.get_ohlcv("MNQ", start_date=day, end_date=day)
                self.assertEqual(list(whole.index[:2]), list(df.index))
                self.assertGreater(len(whole), len(df))
                following = db.get_next_ohlcv_bar("MNQ", after_time=df.index[0].isoformat(), end_date=day)
                self.assertEqual(following["time"], df.index[1].isoformat())

    def test_utc_setting_keeps_other_connection_options(self):
        from psycopg2.extensions import make_dsn

        self.dsn["options"] = make_dsn(self.dsn["America/New_York"], options="-c statement_timeout=4321")
        self.addCleanup(self.dsn.pop, "options")
        self.use("options")
        self.assertEqual(self.sql("SELECT current_setting('timezone'), current_setting('statement_timeout')"),
                         [("UTC", "4321ms")])

    def test_rerun_adds_only_new_bars(self):
        self.use("UTC")
        self.write(*archive_rows(WINTER))
        self.migrate()
        self.write(*archive_rows(WINTER), *archive_rows(SUMMER))
        self.migrate()
        self.assertEqual(self.sql("SELECT count(*), min(ts), max(ts) FROM ohlcv_1m"),
                         [(780, pd.Timestamp("2023-01-03T14:30Z"), pd.Timestamp("2023-07-05T19:59Z"))])

    def test_healthy_older_table_is_verified_then_trusted(self):
        self.use("UTC")
        self.write(*archive_rows(WINTER))
        self.migrate()
        self.sql("DROP TABLE bar_time_checks")  # imported before checks were recorded
        self.migrate()
        # A verified table may grow from an archive that holds only newer bars.
        self.write(*archive_rows(SUMMER))
        self.migrate()
        self.assertEqual(self.sql("SELECT count(*) FROM ohlcv_1m"), [(780,)])
        self.assertEqual(self.sql("SELECT bars FROM bar_time_checks"), [(780,)])

    def test_verify_ignores_the_earlier_check_and_writes_nothing(self):
        self.use("UTC")
        self.migrate()
        self.assertIn("Not rechecked", self.migrate(dry_run=True))
        # Same count and range, so only a full comparison can notice this edit.
        self.sql("UPDATE ohlcv_1m SET close = close + 1 WHERE ts = '2023-01-03T14:35Z'")
        before = self.load_dump()
        self.assertIn("Not rechecked", self.migrate(dry_run=True))
        with self.assertRaises(SystemExit) as stop:
            self.migrate(verify=True)
        self.assertIn("MNQ (unknown)", str(stop.exception))
        self.assertEqual(self.load_dump(), before)

    def test_unconfirmed_save_says_to_verify_before_retrying(self):
        self.use("UTC")
        real = migration.get_connection()
        self.addCleanup(real.close)
        connection = MagicMock(wraps=real)
        connection.commit.side_effect = ConnectionError("connection lost")
        with patch.object(migration, "get_connection", return_value=connection), self.assertRaises(SystemExit) as stop:
            self.migrate()
        self.assertIn("--verify", str(stop.exception))

    def test_outside_writes_cancel_the_earlier_check(self):
        self.use("UTC")
        self.write(*archive_rows(WINTER))
        self.migrate()
        self.sql("INSERT INTO ohlcv_1m VALUES ('2023-01-04T09:30Z', 'MNQ', 1, 1, 1, 1, 1)")
        self.write(*archive_rows(WINTER), *archive_rows(SUMMER))
        with self.assertRaises(SystemExit):
            self.migrate()
        self.assertEqual(self.sql("SELECT count(*) FROM ohlcv_1m"), [(391,)])

    def test_one_unsafe_symbol_stops_every_symbol(self):
        self.use("UTC")
        self.write(*archive_rows(WINTER))
        self.shift()
        before = self.load_dump()
        self.write(*archive_rows(WINTER), *archive_rows(SUMMER))
        # ES sorts first, so it is checked and written before MNQ is refused.
        pq.write_table(pq.read_table(self.path), self.folder / "ES_c_0.parquet")
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                with self.assertRaises(SystemExit) as stop:
                    self.migrate(dry_run=dry_run)
                self.assertIn("MNQ (shifted)", str(stop.exception))
                self.assertNotIn("ES", str(stop.exception).split("See")[0])
                self.assertNotIn("--replace", str(stop.exception))
        self.assertEqual(self.load_dump(), before)
        self.assertEqual(self.sql("SELECT to_regclass('bar_time_checks')"), [(None,)])

    def test_failure_partway_restores_every_symbol_and_its_record(self):
        self.use("UTC")
        self.write(*archive_rows(WINTER))
        pq.write_table(pq.read_table(self.path), self.folder / "ES_c_0.parquet")
        self.migrate()
        checks = "SELECT * FROM bar_time_checks ORDER BY symbol"
        before = self.load_dump(), self.sql(checks)
        self.write(*archive_rows(WINTER), *archive_rows(SUMMER))
        pq.write_table(pq.read_table(self.path), self.folder / "ES_c_0.parquet")
        real = migration.copy_to_db

        def fail_on_second(conn, df, symbol, replace):
            rows = real(conn, df, symbol, replace)
            if symbol == "MNQ":
                raise RuntimeError("disk full")
            return rows

        for options in ({}, {"replace": True, "symbols_filter": ["ES", "MNQ"]}):
            with self.subTest(**options), patch.object(migration, "copy_to_db", fail_on_second):
                with self.assertRaises(RuntimeError):
                    self.migrate(**options)
                self.assertEqual((self.load_dump(), self.sql(checks)), before)

    def test_dry_run_writes_nothing(self):
        self.use("UTC")
        self.assertIn("Would merge 780 rows", self.migrate(dry_run=True))
        self.assertEqual(self.load_dump(), [])
        self.assertEqual(self.sql("SELECT to_regclass('bar_time_checks')"), [(None,)])

    def test_import_blocks_other_writers_while_it_checks(self):
        import psycopg2

        self.use("UTC")
        self.write(*archive_rows(WINTER))
        self.migrate()
        self.sql("DROP TABLE bar_time_checks")
        self.write(*archive_rows(WINTER), *archive_rows(SUMMER))
        real = migration.check_stored_bars
        # An edit to stored bars, a new bar beside them, and one in a month with no bars yet.
        writes = ("UPDATE ohlcv_1m SET close = 1", "DELETE FROM ohlcv_1m",
                  "INSERT INTO ohlcv_1m VALUES ('2023-01-03T12:00Z', 'MNQ', 1, 1, 1, 1, 1)",
                  "INSERT INTO ohlcv_1m VALUES ('2023-03-01T12:00Z', 'MNQ', 1, 1, 1, 1, 1)")
        blocked = []

        def write_meanwhile(*args):
            for statement in writes:
                with closing(psycopg2.connect(self.dsn["UTC"])) as other:
                    cursor = other.cursor()
                    cursor.execute("SET lock_timeout = '50ms'")
                    with self.assertRaises(psycopg2.errors.LockNotAvailable):
                        cursor.execute(statement)
                    blocked.append(statement)
            return real(*args)

        with patch.object(migration, "check_stored_bars", write_meanwhile):
            self.migrate()
        self.assertEqual(len(blocked), len(writes))
        self.assertEqual(self.sql("SELECT count(*) FROM ohlcv_1m"), [(780,)])

    def test_replace_fills_gaps_and_keeps_every_stored_bar(self):
        self.use("UTC")
        self.migrate()
        complete = self.load_dump()
        self.sql("DELETE FROM ohlcv_1m WHERE ts = '2023-01-03T14:35Z'")
        with self.assertRaises(SystemExit):
            self.migrate()
        self.migrate(replace=True, symbols_filter=["MNQ"])
        self.assertEqual(self.load_dump(), complete)
        self.assertEqual(self.sql("SELECT bars FROM bar_time_checks"), [(780,)])

    def test_replace_never_moves_a_shifted_table(self):
        # Every bar can fit the old clock and one still be correct: its real minute is
        # missing from the archive, and a bar five hours later has the same values.
        self.use("UTC")
        self.write(*archive_rows(WINTER))
        self.shift()
        twin = next(archive_rows(date(2023, 1, 4), time(14, 30), 1))
        for name in ("all shifted", "one correct bar hidden by a twin"):
            if name != "all shifted":
                self.sql("INSERT INTO ohlcv_1m VALUES ('2023-01-04T14:30Z', 'MNQ', 100, 101, 99, 100, 1)")
                self.write(*archive_rows(WINTER), twin)
            before = self.load_dump()
            with self.subTest(name), self.assertRaises(SystemExit) as stop:
                self.migrate(replace=True, symbols_filter=["MNQ"])
            self.assertIn("MNQ (shifted)", str(stop.exception))
            self.assertEqual(self.load_dump(), before)
            self.assertEqual(self.sql("SELECT to_regclass('bar_time_checks')"), [(None,)])

    def test_replace_leaves_other_symbols_alone(self):
        self.use("UTC")
        pq.write_table(pq.read_table(self.path), self.folder / "ES_c_0.parquet")
        self.migrate(symbols_filter=["ES"])
        others = "SELECT * FROM ohlcv_1m WHERE symbol = 'ES' ORDER BY ts", "SELECT * FROM bar_time_checks WHERE symbol = 'ES'"
        before = [self.sql(query) for query in others]
        self.migrate(symbols_filter=["MNQ"])
        self.sql("DELETE FROM ohlcv_1m WHERE symbol = 'MNQ' AND ts = '2023-01-03T14:35Z'")
        self.migrate(replace=True, symbols_filter=["MNQ"])
        self.assertEqual([self.sql(query) for query in others], before)
        self.assertEqual(self.sql("SELECT symbol, bars FROM bar_time_checks ORDER BY symbol"), [("ES", 780), ("MNQ", 780)])

    def test_replace_never_deletes_bars_the_archive_lacks(self):
        self.use("UTC")
        self.shift()
        before = self.load_dump()
        everything = [*archive_rows(WINTER), *archive_rows(SUMMER)]
        for name, rows, symbols in (("no symbols named", everything, None), ("missing history", everything[390:], ["MNQ"]),
                                    ("one missing bar", everything[:200] + everything[201:], ["MNQ"])):
            self.write(*rows)
            with self.subTest(name), self.assertRaises(SystemExit):
                self.migrate(replace=True, symbols_filter=symbols)
            self.assertEqual(self.load_dump(), before)

    def test_paid_fetch_resumes_only_from_verified_bars(self):
        self.use("UTC")
        self.shift()
        resume = fetch_databento.resolve_incremental_start
        self.assertEqual(resume("MNQ.c.0", "auto"), ("2023-07-05T20:00:00", "parquet"))
        with patch.object(fetch_databento, "DATA_DIR", self.folder / "none"), redirect_stdout(io.StringIO()):
            for source in ("auto", "db"):
                with self.subTest(source=source), self.assertRaises(SystemExit):
                    resume("MNQ.c.0", source)
            self.sql("TRUNCATE ohlcv_1m")
            self.migrate()
            for source in ("auto", "db"):
                self.assertEqual(resume("MNQ.c.0", source), ("2023-07-05T20:00:00", "db"))


class HypertableClockTests(DatabaseClockTests):
    """The same tests on the production schema. CI provides TimescaleDB."""

    @classmethod
    def schema(cls):
        if not cls.admin("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'"):
            if os.environ.get("CI"):
                raise AssertionError("CI must run these tests on TimescaleDB")
            raise unittest.SkipTest("requires TimescaleDB")
        return (Path(migration.__file__).parent / "schema.sql").read_text()

    def candles(self, interval, **dates):
        df = db.get_ohlcv("MNQ", interval, **dates)
        return df.rename_axis("date")

    def test_database_and_archive_build_the_same_candles(self):
        self.write(*trading_days(*CLOCK_CHANGE_DAYS))
        for zone in self.dsn:
            self.use(zone)
            self.migrate()
            for interval in ("1min", "5min", "1h", "4h", "1d", "1w"):
                every, _, _ = data_loader._load_parquet_frame("MNQ", interval)
                ranges = [(None, None), (every.index[1].isoformat(), every.index[-2].isoformat()),
                          ("2023-03-10T15:07:00Z", "2023-11-03T15:07:00Z")]
                if interval in ("1d", "1w"):
                    ranges.append(("2023-03-10", "2023-11-06"))
                for start, end in ranges:
                    with self.subTest(zone=zone, interval=interval, start=start):
                        expected, _, _ = data_loader._load_parquet_frame("MNQ", interval, start, end)
                        pd.testing.assert_frame_equal(
                            self.candles(interval, start_date=start, end_date=end), expected, check_freq=False)

    def test_paper_replay_steps_through_the_same_whole_candles(self):
        self.use("UTC")
        self.write(*trading_days(*CLOCK_CHANGE_DAYS))
        self.migrate()
        for interval in ("1min", "15min", "1d", "1w"):
            every = self.candles(interval)
            start, end = every.index[1].isoformat(), every.index[-2].isoformat()
            with self.subTest(interval=interval):
                seen, after = [], None
                while bar := db.get_next_ohlcv_bar("MNQ", interval, after_time=after, start_date=start, end_date=end):
                    after = bar["time"]
                    seen.append(bar)
                    # A restarted worker rebuilds its history up to the last candle it used.
                    latest = self.candles(interval, start_date=start, end_date=after).iloc[-1]
                    self.assertEqual((latest.close, latest.volume), (bar["close"], bar["volume"]))
                self.assertEqual([pd.Timestamp(bar["time"]) for bar in seen], list(every.index[1:-1]))
                self.assertEqual([bar["close"] for bar in seen], list(every.close[1:-1]))

    def test_research_windows_list_the_candles_that_load(self):
        self.use("UTC")
        self.write(*trading_days(*CLOCK_CHANGE_DAYS))
        self.migrate()
        start, end = pd.Timestamp("2023-03-10T15:07Z"), pd.Timestamp("2023-11-03T15:07Z")
        for interval in ("1min", "1h", "1d", "1w"):
            with self.subTest(interval=interval):
                listed = list_research_bar_timestamps(symbol="MNQ", interval=interval, start_time=start, end_time=end)
                self.assertEqual(listed, list(self.candles(interval, start_date=start.isoformat(), end_date=end.isoformat()).index))

    def test_bars_are_stored_in_monthly_chunks(self):
        self.use("UTC")
        self.migrate()
        self.assertEqual(self.sql("SELECT count(*) FROM show_chunks('ohlcv_1m')"), [(2,)])

    def test_hourly_bars_are_right_after_a_reload_and_full_refresh(self):
        self.use("UTC")
        refresh = "CALL refresh_continuous_aggregate('ohlcv_1h', NULL, NULL)"
        self.shift()
        self.admin(refresh, self.dsn["UTC"])
        first = "SELECT min(bucket) FROM ohlcv_1h WHERE symbol = 'MNQ'"
        self.assertEqual(self.sql(first), [(pd.Timestamp("2023-01-03T09:00Z"),)])
        self.sql("TRUNCATE ohlcv_1m")
        self.migrate()
        self.admin(refresh, self.dsn["UTC"])
        self.assertEqual(self.sql(first), [(pd.Timestamp("2023-01-03T14:00Z"),)])


if __name__ == "__main__":
    unittest.main()
