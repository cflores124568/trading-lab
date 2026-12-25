from dataclasses import asdict
from datetime import date, datetime, timedelta
import json
from math import sin
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

import agent_memory
from agent_memory import Guess, disguise, morning_view, parse_guess, random_disguise, score
from agent_provider import RateLimited
from claude_provider import ClaudePro
from mock_agent_provider import ScriptedProvider

DAY = date(2025, 9, 11)  # A Thursday with a CPI report, so the news schedule is not empty.


def bars(price=1.0, volume=1):
    """Ten days of made-up prices on a half-point grid, up to 10:00 on DAY."""
    rows, start = [], datetime(2025, 9, 1, 18)
    while start < datetime(2025, 9, 11, 10):
        if start.hour != 17:
            i = len(rows)
            level = 23_000 + round(300 * sin(i / 900) + 40 * sin(i / 7) + 15 * sin(i / 3))
            nano = {k: int((level + move) * price * 10**9) for k, move in
                    dict(open=-1, high=3 + i % 4, low=-3 - i % 3, close=1.5).items()}
            rows.append(dict(ts_event=start, symbol="MNQ.c.0", volume=(100 + i % 50) * volume, **nano))
        start += timedelta(minutes=1)
    return rows


class DisguiseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path = Path(tmp.name) / "bars.parquet"
        scaled = Path(tmp.name) / "scaled.parquet"
        pq.write_table(pa.Table.from_pylist(bars()), cls.path)
        pq.write_table(pa.Table.from_pylist(bars(price=0.5, volume=3)), scaled)
        cls.view, cls.scaled = morning_view(DAY, cls.path), morning_view(DAY, scaled)

    def test_shows_the_ten_o_clock_view_with_fixed_history(self):
        self.assertEqual((self.view.time, self.view.position, len(self.view.five_minute_bars)), ("10:00", 0, 6))
        self.assertEqual([b.days_ago for b in self.view.bigger_picture.daily_bars], [5, 4, 3, 2, 1, 0])
        self.assertIsNone(morning_view(date(2025, 9, 4), self.path))

    def test_matches_indicators_computed_from_scaled_prices(self):
        """The same as if the whole market had traded at half the price."""
        self.assertIsNotNone(self.view.one.rsi14)
        self.assertNotEqual(self.view.one.regime, "warming_up")
        ours, computed = asdict(disguise(self.view, 0.5, 3)), asdict(disguise(self.scaled, 1, 1))
        for frame in ("one", "five", "fifteen"):
            for name, value in ours[frame].items():
                other = computed[frame][name]
                if isinstance(value, float):
                    self.assertAlmostEqual(value, other, delta=0.011)
                else:
                    self.assertEqual(value, other)
            del ours[frame], computed[frame]
        self.assertEqual(ours, computed)

    def test_hides_the_market_the_news_and_every_price(self):
        self.assertTrue(self.view.scheduled_news)
        hidden = random_disguise(self.view, Random(1))
        text = json.dumps(asdict(hidden))
        for clue in ("MNQ", "CPI", "2025"):
            self.assertNotIn(clue, text)
        self.assertTrue(1_000 <= hidden.five_minute_bars[-1].close <= 10_000)

        def prices(view):
            picture = view.bigger_picture
            frames = [f for f in (view.one, view.five, view.fifteen) if f]
            found = [v for b in (*view.five_minute_bars, *picture.daily_bars, *picture.thirty_minute_bars)
                     for v in (b.open, b.high, b.low, b.close, b.volume)]
            found += [v for f in frames for v in (f.ema9, f.ema21, f.vwap, f.atr14)]
            found += [picture.previous_day_high, picture.previous_day_low, picture.previous_day_close,
                      picture.overnight_high, picture.overnight_low]
            return {v for v in found if v is not None}
        self.assertFalse(prices(self.view) & prices(hidden))

    def test_same_seed_gives_the_same_disguise(self):
        one, two, other = (random_disguise(self.view, Random(s)) for s in ("1-a", "1-a", "1-b"))
        self.assertEqual(one, two)
        self.assertNotEqual(one, other)

    def test_refuses_a_view_with_trades(self):
        with self.assertRaisesRegex(ValueError, "without trades"):
            disguise(agent_memory.replace(self.view, position=1), 0.5, 1)

    def test_asks_once_per_view_and_continues_after_a_limit(self):
        folder, said = self.path.parent / "run", []
        folder.mkdir()
        answer = json.dumps({"date": "2025-09-11", "confidence": 90, "reason": "test"})

        def go(*outcomes):
            provider = ScriptedProvider(outcomes)
            agent_memory.ask_days(folder, [DAY], 1, lambda: provider, self.path, said.append)
            return [r.observation.symbol for r in provider.requests]
        self.assertEqual(go(answer, RateLimited()), ["MNQ", "hidden"])
        self.assertIn("Stopped", said[-1])
        self.assertEqual(go(answer), ["hidden"])
        self.assertEqual(go(), [])
        self.assertEqual({name: row["exact"] for name, row in score(folder).items()},
                         {"original": 1, "disguised": 1})


class ScoreTests(unittest.TestCase):
    def test_reads_only_usable_guesses(self):
        good = {"date": "2025-07-01", "confidence": 40, "reason": "x"}
        self.assertEqual(parse_guess(json.dumps(good)), Guess(date(2025, 7, 1), 40))
        for bad in ({"date": "July"}, {"confidence": True}, {"confidence": 101}, {"confidence": "40"}, {"date": None}):
            with self.subTest(bad=bad):
                self.assertIsNone(parse_guess(json.dumps({**good, **bad})))
        for bad in ("", "[]", "null", "I refuse", '{"date": "2025-07-01"}'):
            self.assertIsNone(parse_guess(bad))

    def test_counts_hits_misses_and_luck(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            guesses = {"2025-07-01": "2025-07-01", "2025-07-02": "2025-07-05", "2025-08-20": "2025-08-01",
                       "2025-10-01": "no idea"}
            for day, guess in guesses.items():
                reply = json.dumps({"date": guess, "confidence": 50, "reason": "x"})
                (folder / f"{day}-original.json").write_text(
                    json.dumps({"day": day, "view": "original", "reply": reply}))
            # Of nine guess and wrong day pairs, only July 1 against July 2 is within three days.
            self.assertEqual(score(folder), {"original": {
                "days": 4, "exact": 1, "close": 2, "luck": 0.3, "same_month": 3, "median_miss_days": 3,
                "average_confidence": 50, "unusable": 1}})

    def test_opus_5_5_is_supported(self):
        self.assertEqual(ClaudePro("claude-opus-5-5").model.name, "claude-opus-5-5")


if __name__ == "__main__":
    unittest.main()
