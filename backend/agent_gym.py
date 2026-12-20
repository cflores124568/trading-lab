"""Offline Phase 5A replay. All prices and P&L are in gross points."""

import argparse
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class Bar:
    open: float
    close: float


@dataclass(frozen=True)
class HistoricalBar(Bar):
    ts_event: str
    symbol: str


class NoBars(ValueError):
    """No records for the requested calendar date."""


def historical_bars(symbol: str, day: date, folder=Path(__file__).parent / "data/futures_1m"):
    """Read one calendar day in the local Databento files' stored clock."""
    import pyarrow.parquet as pq

    start = datetime.combine(day, datetime.min.time())
    table = pq.read_table(
        folder / f"{symbol}_c_0.parquet",
        columns=["ts_event", "open", "close", "symbol"],
        filters=[("ts_event", ">=", start), ("ts_event", "<", start + timedelta(days=1))],
    )
    if not len(table):
        raise NoBars(f"No bars for {symbol} on {day}")
    if not 2 <= len(table) <= 1440:
        raise ValueError("Expected 2 to 1440 one-minute bars for this date")
    bars = []
    previous = None
    for row in table.to_pylist():
        stamp = row["ts_event"]
        if previous is not None and stamp <= previous:
            raise ValueError("Expected strictly increasing timestamps")
        if row["symbol"] != f"{symbol}.c.0" or any(
            type(row[key]) is not int for key in ("open", "close")
        ):
            raise ValueError("Expected matching continuous contract and integer nanoprices")
        bars.append(HistoricalBar(row["open"] / 1e9, row["close"] / 1e9,
                                  stamp.isoformat(), row["symbol"]))
        previous = stamp
    return tuple(bars)


SYMBOLS = ("MES", "ES", "MNQ", "NQ", "MGC", "GC")

DEMO = (
    Bar(100, 101), Bar(101, 103), Bar(105, 106), Bar(106, 104),
    Bar(103, 102), Bar(101, 99), Bar(98, 100), Bar(102, 103),
)


@dataclass(frozen=True)
class Observation:
    history: tuple[Bar, ...]
    position: int
    equity: float


@dataclass(frozen=True)
class Step:
    observation: Observation
    action: str
    next_open: float
    position: int
    reward: float
    equity: float


def momentum(view: Observation) -> str:
    """Reference policy follows consecutive closes, exiting before reversing."""
    if len(view.history) < 2:
        return "hold"
    previous, current = view.history[-2:]
    change = current.close - previous.close
    if view.position:
        return "exit" if change * view.position < 0 else "hold"
    if change == 0:
        return "hold"
    return "buy" if change > 0 else "sell"


def replay(bars: tuple[Bar, ...], policy: Callable[[Observation], str]):
    position = equity = 0
    for i in range(1, len(bars)):
        view = Observation(bars[:i], position, equity)
        action = policy(view)
        targets = {"hold": position}
        if position:
            targets["exit"] = 0
        else:
            targets.update(buy=1, sell=-1)
        if not isinstance(action, str) or action not in targets:
            raise ValueError(f"Invalid action at bar {i}. Expected {list(targets)}")

        # Only the old position earns the gap before the next open.
        following = bars[i]
        gap = position * (following.open - bars[i - 1].close)
        position = targets[action]
        reward = gap + position * (following.close - following.open)
        equity += reward
        yield Step(view, action, following.open, position, reward, equity)


def interactive(view: Observation) -> str:
    choices = ("hold", "exit") if view.position else ("hold", "buy", "sell")
    print("Closes so far", [b.close for b in view.history])
    while True:
        action = input(" / ".join(choices) + " > ").strip().lower()
        if action in choices:
            return action


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--play", action="store_true", help="Choose each action manually")
    mode.add_argument("--jsonl", action="store_true", help="Print the baseline decision trace")
    parser.add_argument("--symbol", choices=SYMBOLS)
    parser.add_argument("--date", type=date.fromisoformat, help="Stored calendar date YYYY-MM-DD")
    args = parser.parse_args()
    if bool(args.symbol) != bool(args.date):
        parser.error("--symbol and --date must be supplied together")
    bars, label = DEMO, "Synthetic"
    if args.symbol:
        try:
            bars = historical_bars(args.symbol, args.date)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        label = f"{args.symbol} {args.date}"
    if not args.jsonl:
        print(f"{label} replay | one unit | gross points | final position marked to close")
        print("Bar  Close  Action  Next open  Position  Reward  Total")
    for step in replay(bars, interactive if args.play else momentum):
        if args.jsonl:
            print(json.dumps(asdict(step)))
        else:
            history = step.observation.history
            print(f"{len(history):3}  {history[-1].close:5}  {step.action:6}  "
                  f"{step.next_open:9}  {step.position:+8}  {step.reward:+6}  {step.equity:+5}")


if __name__ == "__main__":
    main()
