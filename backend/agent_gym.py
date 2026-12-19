"""Offline Phase 5A replay. All prices and P&L are in synthetic points."""

import argparse
from dataclasses import asdict, dataclass
import json
from typing import Callable


@dataclass(frozen=True)
class Bar:
    open: int
    close: int


DEMO = (
    Bar(100, 101), Bar(101, 103), Bar(105, 106), Bar(106, 104),
    Bar(103, 102), Bar(101, 99), Bar(98, 100), Bar(102, 103),
)


@dataclass(frozen=True)
class Observation:
    history: tuple[Bar, ...]
    position: int
    equity: int


@dataclass(frozen=True)
class Step:
    observation: Observation
    action: str
    next_open: int
    position: int
    reward: int
    equity: int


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
    args = parser.parse_args()
    if not args.jsonl:
        print("Synthetic replay | one unit | gross points | final position marked to close")
        print("Bar  Close  Action  Next open  Position  Reward  Total")
    for step in replay(DEMO, interactive if args.play else momentum):
        if args.jsonl:
            print(json.dumps(asdict(step)))
        else:
            history = step.observation.history
            print(f"{len(history):3}  {history[-1].close:5}  {step.action:6}  "
                  f"{step.next_open:9}  {step.position:+8}  {step.reward:+6}  {step.equity:+5}")


if __name__ == "__main__":
    main()
