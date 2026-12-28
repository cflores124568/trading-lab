from datetime import date, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from agent_context import Background
from agent_day import run_day, scripted_replies
from market_hours import NY
from mock_agent_provider import ScriptedProvider
from test_agent_day import RULES

DAY = date(2025, 9, 17)  # A Wednesday.
OPEN = datetime(2025, 9, 17, 9, 30, tzinfo=NY)


def minutes(start, end, price):
    """Flat candles at a price, one point tall on each side."""
    rows = []
    while start < end:
        nano = price * 10**9
        rows.append(dict(ts_event=start, symbol="MNQ.c.0", open=nano, close=nano,
                         high=nano + 10**9, low=nano - 10**9, volume=1))
        start += timedelta(minutes=1)
    return rows


def trading_day(day, price, until=17):
    return minutes(datetime(day.year, day.month, day.day, 18) - timedelta(days=1),
                   datetime(day.year, day.month, day.day, until), price)


class ContextTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "bars.parquet"

    def write(self, *groups):
        pq.write_table(pa.Table.from_pylist([row for rows in groups for row in rows]), self.path)

    def test_levels_before_the_open(self):
        self.write(trading_day(date(2025, 9, 15), 100), trading_day(date(2025, 9, 16), 200),
                   trading_day(DAY, 300))
        view = Background(DAY, OPEN, self.path).view()
        self.assertEqual((view.previous_day_high, view.previous_day_low, view.previous_day_close), (201, 199, 200))
        self.assertEqual((view.overnight_high, view.overnight_low), (301, 299))
        self.assertEqual([(b.days_ago, b.close, b.volume) for b in view.daily_bars],
                         [(2, 100, 1380), (1, 200, 1380), (0, 300, 930)])
        self.assertEqual((len(view.thirty_minute_bars), view.thirty_minute_bars[0].end,
                          view.thirty_minute_bars[-1].end), (31, "18:30", "09:30"))

    def test_prices_after_the_open_are_never_loaded(self):
        before = trading_day(date(2025, 9, 16), 200), minutes(datetime(2025, 9, 16, 18), datetime(2025, 9, 17, 9, 30), 300)
        views = []
        for later in (300, 900):
            self.write(*before, minutes(datetime(2025, 9, 17, 9, 30), datetime(2025, 9, 17, 17), later))
            views.append(Background(DAY, OPEN, self.path).view())
        self.assertEqual(*views)

    def test_contract_change_drops_older_prices(self):
        friday = minutes(datetime(2025, 9, 11, 18), datetime(2025, 9, 12, 9, 30), 200)
        self.write(trading_day(date(2025, 9, 11), 100), friday, trading_day(date(2025, 9, 15), 500))
        opened = datetime(2025, 9, 15, 9, 30, tzinfo=NY)
        view = Background(date(2025, 9, 15), opened, self.path).view()
        self.assertIsNone(view.previous_day_high)
        self.assertEqual([(b.days_ago, b.close) for b in view.daily_bars], [(0, 500)])
        view = Background(DAY, OPEN, self.path).view()
        self.assertEqual([(b.days_ago, b.close) for b in view.daily_bars], [(2, 500)])
        self.assertIsNone(view.previous_day_close)
        self.assertEqual((view.overnight_high, view.thirty_minute_bars), (None, ()))

    def test_full_run_updates_context_and_keeps_the_basic_view_unchanged(self):
        self.write(trading_day(date(2025, 9, 16), 200), trading_day(DAY, 300))
        logs = {}
        for context in (False, True):
            rows = logs[context] = []
            provider = ScriptedProvider(scripted_replies([], DAY, 15))
            report = run_day(DAY, provider, rows.append, rules=RULES, max_requests=30, every=15,
                             context=context, path=self.path)
            self.assertEqual(report["prompt_version"], "day-v4" if context else "day-v2")
        for basic, wider in zip(logs[False], logs[True]):
            picture = wider["view"].pop("bigger_picture")
            self.assertEqual(basic["view"], wider["view"])
        self.assertEqual(picture["thirty_minute_bars"][-1]["end"], "15:30")  # Asked at 15:45.
        self.assertEqual(picture["daily_bars"][-1]["volume"], 930 + 375)
        self.assertNotIn("2025", json.dumps(picture))

    def test_overnight_gap_does_not_make_a_completed_half_hour(self):
        night = trading_day(DAY, 300)
        # Duplicate one minute to keep the row count unchanged.
        night[4] = night[3]
        self.write(trading_day(date(2025, 9, 16), 200), night)
        view = Background(DAY, OPEN, self.path).view()
        self.assertEqual(view.previous_day_close, 200)
        self.assertEqual(view.thirty_minute_bars[0].end, "19:00")
        self.assertIsNone(view.overnight_high)
        self.assertIsNone(view.overnight_low)

    def test_missing_prior_close_is_unavailable(self):
        self.write(trading_day(date(2025, 9, 16), 200, until=15), trading_day(DAY, 300))
        view = Background(DAY, OPEN, self.path).view()
        self.assertIsNone(view.previous_day_close)
        self.assertEqual(view.overnight_high, 301)
