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
from unittest.mock import patch
import uuid

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from agent_sessions import mnq_session
from db import migrate_parquet_to_pg as migration
import fetch_databento
from schemas import BacktestRequest, Strategy
from services import data_loader, db
from services.backtest_service import build_backtest_result
from services.indicators import add_all_indicators
from services.strategy import generate_signals

WINTER, SUMMER = date(2023, 1, 3), date(2023, 7, 5)
OPENS = {WINTER: "2023-01-03T14:30:00", SUMMER: "2023-07-05T13:30:00"}


def archive_rows(day, first=time(9, 30), count=390):
    """Flat for the 15-minute opening range, then a breakout."""
    start = datetime.combine(day, first)
    for i in range(count):
        price = (100 if i < 15 else 102) * 10**9
        yield dict(ts_event=start + timedelta(minutes=i), open=price, high=price + 10**9,
                   low=price - 10**9, close=price, volume=i + 1, symbol="MNQ.c.0")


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

    def test_daily_and_weekly_bars_keep_the_utc_label(self):
        for interval in ("1d", "1w"):
            with self.subTest(interval=interval):
                df, _, _ = data_loader._load_parquet_frame("MNQ", interval)
                self.assertEqual((str(df.index.tz), len(df)), ("UTC", 2))

    def test_unsupported_archives_are_refused_by_every_reader(self):
        bar = next(archive_rows(WINTER))
        no_name = {("date" if k == "ts_event" else k): v for k, v in bar.items()}
        for rows in ([no_name], [{**bar, "ts_event": "2023-01-03 09:30"}],
                     [{**bar, "ts_event": datetime(2023, 3, 12, 2, 30)}], [{**bar, "ts_event": datetime(2023, 11, 5, 1, 30)}]):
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
            "missing bar": (good.drop(good.index[5]), "unknown"),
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

    def test_refetched_bars_can_still_be_replaced(self):
        revised = self.good + 1
        check = self.check(revised)
        self.assertEqual((check.state, check.replaceable), ("unknown", True))


@unittest.skipUnless(os.environ.get("PAPER_FENCING_TEST_DSN"), "requires isolated PAPER_FENCING_TEST_DSN")
class DatabaseClockTests(ArchiveCase):
    @classmethod
    def setUpClass(cls):
        import psycopg2
        from psycopg2.extensions import make_dsn

        dsn = os.environ["PAPER_FENCING_TEST_DSN"]

        def admin(statement):
            with closing(psycopg2.connect(dsn)) as connection:
                connection.autocommit = True
                connection.cursor().execute(statement)

        cls.dsn = {}
        for zone in ("UTC", "America/New_York"):
            name = "market_time_" + uuid.uuid4().hex
            admin(f"CREATE DATABASE {name}")
            cls.addClassCleanup(admin, f"DROP DATABASE {name}")
            admin(f"ALTER DATABASE {name} SET timezone = '{zone}'")
            cls.dsn[zone] = make_dsn(dsn, dbname=name)
            with closing(psycopg2.connect(cls.dsn[zone])) as connection, connection:
                connection.cursor().execute(
                    "CREATE TABLE ohlcv_1m (ts TIMESTAMPTZ NOT NULL, symbol TEXT NOT NULL, open FLOAT8, high FLOAT8,"
                    " low FLOAT8, close FLOAT8, volume FLOAT8, UNIQUE (symbol, ts))")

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

    def test_failure_partway_saves_nothing(self):
        self.use("UTC")
        pq.write_table(pq.read_table(self.path), self.folder / "ES_c_0.parquet")
        real = migration.copy_to_db

        def fail_on_second(conn, df, symbol, replace):
            if symbol == "MNQ":
                raise RuntimeError("disk full")
            return real(conn, df, symbol, replace)

        with patch.object(migration, "copy_to_db", fail_on_second), self.assertRaises(RuntimeError):
            self.migrate()
        self.assertEqual(self.load_dump(), [])

    def test_dry_run_writes_nothing(self):
        self.use("UTC")
        self.assertIn("Would merge 780 rows", self.migrate(dry_run=True))
        self.assertEqual(self.load_dump(), [])
        self.assertEqual(self.sql("SELECT to_regclass('bar_time_checks')"), [(None,)])

    def test_import_blocks_other_writers_while_it_checks(self):
        import psycopg2

        self.use("UTC")
        real = migration.check_stored_bars

        def write_meanwhile(*args):
            with closing(psycopg2.connect(self.dsn["UTC"])) as other, self.assertRaises(psycopg2.errors.LockNotAvailable):
                cursor = other.cursor()
                cursor.execute("SET lock_timeout = '50ms'")
                cursor.execute("INSERT INTO ohlcv_1m VALUES (now(), 'MNQ', 1, 1, 1, 1, 1)")
            return real(*args)

        with patch.object(migration, "check_stored_bars", write_meanwhile):
            self.migrate()
        self.assertEqual(self.sql("SELECT count(*) FROM ohlcv_1m"), [(780,)])

    def test_replace_repairs_a_shifted_table(self):
        self.use("UTC")
        self.shift()
        self.migrate(replace=True, symbols_filter=["MNQ"])
        self.assertEqual(self.sql("SELECT count(*), min(ts) FROM ohlcv_1m"), [(780, pd.Timestamp("2023-01-03T14:30Z"))])
        self.assertEqual(self.sql("SELECT bars FROM bar_time_checks"), [(780,)])

    def test_replace_never_deletes_bars_the_archive_lacks(self):
        self.use("UTC")
        self.shift()
        before = self.load_dump()
        self.write(*archive_rows(SUMMER))
        for symbols in (None, ["MNQ"]):
            with self.subTest(symbols=symbols), self.assertRaises(SystemExit):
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
            self.migrate(replace=True, symbols_filter=["MNQ"])
            for source in ("auto", "db"):
                self.assertEqual(resume("MNQ.c.0", source), ("2023-07-05T20:00:00", "db"))


if __name__ == "__main__":
    unittest.main()
