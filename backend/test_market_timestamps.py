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
from services import data_loader, db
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
                self.assertEqual(df.index[0], pd.Timestamp(opening))
                replay = [event.minute for event in mnq_session(day, self.path)]
                self.assertEqual(list(df.index.tz_localize("UTC")), [bar.start for bar in replay])
                self.assertEqual(list(df.close), [bar.close for bar in replay])

    def test_opening_range_breakout_fires_at_the_same_new_york_time(self):
        for day in OPENS:
            with self.subTest(day=day):
                df, _, _ = data_loader._load_parquet_frame("MNQ", start_date=str(day), end_date=str(day))
                signal, = orb_signals(df).index.tz_localize("UTC").tz_convert("America/New_York")
                self.assertEqual(signal.time(), time(9, 45))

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

    def sql(self, statement, *params):
        with db._conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(statement, params)
                rows = cursor.fetchall() if cursor.description else None
            connection.commit()
        return rows

    def migrate(self, **options):
        with redirect_stdout(io.StringIO()) as output:
            migration.migrate(None, **{"dry_run": False, "replace": False, **options})
        return output.getvalue()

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

    def test_refuses_to_mix_correct_bars_into_a_shifted_table(self):
        self.use("UTC")
        self.write(*archive_rows(WINTER))
        self.shift()
        before = self.sql("SELECT * FROM ohlcv_1m ORDER BY ts")
        self.write(*archive_rows(WINTER), *archive_rows(SUMMER))
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                with self.assertRaises(SystemExit) as stop:
                    self.migrate(dry_run=dry_run)
                self.assertIn("--replace", str(stop.exception))
        self.assertEqual(self.sql("SELECT * FROM ohlcv_1m ORDER BY ts"), before)

    def test_replace_repairs_a_shifted_table(self):
        self.use("UTC")
        self.shift()
        self.migrate(replace=True)
        self.assertEqual(self.sql("SELECT count(*), min(ts) FROM ohlcv_1m"), [(780, pd.Timestamp("2023-01-03T14:30Z"))])


if __name__ == "__main__":
    unittest.main()
