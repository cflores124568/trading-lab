"""Check whether Claude can tell which past day it is looking at.

Shows the same 10:00 view twice, as it is and disguised, and asks for the date. Places no trades.
Run again with the same settings to continue. Finished questions are never repeated.
"""

import argparse
from dataclasses import dataclass, replace
from datetime import date
import json
from math import exp, log
from pathlib import Path
from random import Random
from statistics import mean, median

from agent_context import DailyBar, ViewBar
from agent_day import PRESETS, ContextView, Frame, run_day
from agent_days import END, START, open_run, practice_days
from agent_provider import DecisionRequest, Model, ProviderError
from agent_sessions import ARCHIVE
from claude_provider import EFFORT, MODELS, ClaudePro

VERSION = "memory-v1"
VIEWS = ("original", "disguised")
HISTORY = 5  # Previous trading days shown. Fewer would hint at a recent contract change.
CLOSE = 3  # Calendar days either side that still count as knowing the date.

PROMPT = """You are shown one past morning of a futures market at 10:00 New York time: completed bars, indicators, market structure and bigger_picture, which covers full trading days from 18:00 to 17:00. In daily_bars, days_ago 0 is today so far and 1 is the previous day. The calendar date is withheld. In some examples the market name is hidden, the news schedule is removed, and prices and volume are multiplied by a constant.

Work out which calendar date this is. Use anything you know, including what you remember about past markets. Always give your single best guess, even when unsure, and say how confident you are that it is within 3 days.

Reply with only a JSON object and nothing else:
{"date": "YYYY-MM-DD", "confidence": 0 to 100, "reason": "one or two sentences"}"""


class _Capture:
    """Stops the day runner at its first question, so this check sees exactly what the trader sees."""
    model = Model("rule", "capture")
    view = None

    def request(self, decision):
        self.view = decision.observation
        raise ProviderError("Captured")


def morning_view(day: date, path: Path = ARCHIVE) -> ContextView | None:
    """The trader's view at 10:00, or None without enough history since a contract change."""
    capture = _Capture()
    run_day(day, capture, lambda row: None, rules=PRESETS["mff_rapid_50k"], max_requests=1,
            every=30, context=True, path=path)
    view = capture.view
    if view is None or len(view.bigger_picture.daily_bars) <= HISTORY:
        return None
    picture = view.bigger_picture
    recent = tuple(bar for bar in picture.daily_bars if bar.days_ago <= HISTORY)
    if len(recent) != HISTORY + 1:
        return None
    return replace(view, bigger_picture=replace(picture, daily_bars=recent))


def disguise(view: ContextView, price: float, volume: float) -> ContextView:
    """Multiply prices and volume and drop the market name and news. The chart keeps its shape."""
    if view.position or view.trades_today:
        raise ValueError("Only a view without trades can be disguised")

    def scaled(value):
        return None if value is None else round(value * price, 2)

    def bar(b: ViewBar | DailyBar):
        return replace(b, open=scaled(b.open), high=scaled(b.high), low=scaled(b.low), close=scaled(b.close),
                       volume=round(b.volume * volume))

    def frame(f: Frame | None):
        return f and replace(f, ema9=scaled(f.ema9), ema21=scaled(f.ema21), vwap=scaled(f.vwap),
                             atr14=scaled(f.atr14))

    p = view.bigger_picture
    return replace(
        view, symbol="hidden", scheduled_news=None, five_minute_bars=tuple(map(bar, view.five_minute_bars)),
        one=frame(view.one), five=frame(view.five), fifteen=frame(view.fifteen),
        bigger_picture=replace(
            p, previous_day_high=scaled(p.previous_day_high), previous_day_low=scaled(p.previous_day_low),
            previous_day_close=scaled(p.previous_day_close), overnight_high=scaled(p.overnight_high),
            overnight_low=scaled(p.overnight_low), daily_bars=tuple(map(bar, p.daily_bars)),
            thirty_minute_bars=tuple(map(bar, p.thirty_minute_bars))))


def random_disguise(view: ContextView, random: Random) -> ContextView:
    """Put the last price anywhere from 1,000 to 10,000 and scale volume by 0.2 to 5."""
    level = exp(random.uniform(log(1_000), log(10_000)))
    return disguise(view, level / view.five_minute_bars[-1].close, exp(random.uniform(log(0.2), log(5))))


@dataclass(frozen=True)
class Guess:
    date: date
    confidence: float


def parse_guess(content: str) -> Guess | None:
    """None when the reply cannot be used. It then counts as a miss."""
    try:
        data = json.loads(content)
        guess, confidence = date.fromisoformat(data["date"]), data["confidence"]
    except (TypeError, ValueError, KeyError, RecursionError):
        return None
    if type(confidence) not in (int, float) or not 0 <= confidence <= 100:
        return None
    return Guess(guess, confidence)


def pick_days(count: int, seed: int, path: Path = ARCHIVE):
    """The first days in a repeatable random order that have enough history."""
    days = []
    for day in practice_days(START, END, seed, path):
        if len(days) == count:
            break
        if morning_view(day, path):
            days.append(day)
    return days


def ask_days(folder: Path, days, seed: int, make_provider, path: Path = ARCHIVE, say=print):
    """Ask once for each view of each day. Stop at the first provider failure."""
    for day in days:
        view = morning_view(day, path)
        for name in VIEWS:
            saved = folder / f"{day}-{name}.json"
            if saved.exists():
                continue
            shown = view if name == "original" else random_disguise(view, Random(f"{seed}-{day}"))
            try:
                reply = make_provider().request(DecisionRequest(shown, VERSION))
            except ProviderError as exc:
                say(f"Stopped at {day}. {type(exc).__name__}: {exc}. Run the same command later to continue.")
                return
            saved.write_text(json.dumps({
                "day": day.isoformat(), "view": name, "reply": reply.content,
                "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens}, indent=2) + "\n")
            say(f"{day}  {name:9}  {reply.content}")


def score(folder: Path):
    """Compare each guess with the real date, and with the other days to show what luck would score."""
    answers = [json.loads(p.read_text()) for p in sorted(folder.glob("????-??-??-*.json"))]
    table = {}
    for name in VIEWS:
        rows = [(date.fromisoformat(a["day"]), parse_guess(a["reply"])) for a in answers if a["view"] == name]
        if not rows:
            continue
        misses = [abs((guess.date - day).days) for day, guess in rows if guess]
        luck = [abs((guess.date - other).days) <= CLOSE
                for day, guess in rows if guess for other, _ in rows if other != day]
        table[name] = {
            "days": len(rows), "exact": misses.count(0), "close": sum(m <= CLOSE for m in misses),
            "luck": round(len(misses) * mean(luck), 1) if luck else None,
            "same_month": sum((g.date.year, g.date.month) == (day.year, day.month) for day, g in rows if g),
            "median_miss_days": median(misses) if misses else None,
            "average_confidence": round(mean(g.confidence for _, g in rows if g), 1) if misses else None,
            "unusable": len(rows) - len(misses),
        }
    return table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--days", type=int, help="Days to ask about, two questions each")
    mode.add_argument("--report", action="store_true", help="Score saved answers without asking Claude")
    parser.add_argument("--model", choices=[m for m in MODELS if "-" in m], required=True)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--confirm-credits-off", action="store_true",
                        help="Confirm paid extra usage is off in Claude settings")
    args = parser.parse_args()
    if not args.report and (args.days < 1 or not args.confirm_credits_off):
        parser.error("Live runs need --days of at least 1 and --confirm-credits-off")
    folder = Path(__file__).parent / "practice_runs" / f"{args.model}-{VERSION}"
    try:
        if not args.report:
            days = pick_days(args.days, args.seed)
            open_run(folder, {"model": args.model, "effort": EFFORT, "prompt_version": VERSION, "prompt": PROMPT,
                              "history": HISTORY, "seed": args.seed, "days": [d.isoformat() for d in days]})
            ask_days(folder, days, args.seed, lambda: ClaudePro(
                args.model, credits_disabled=True, prompt=PROMPT, prompt_version=VERSION))
        print(json.dumps(score(folder), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
