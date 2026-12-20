"""Run independent daily Phase 5A momentum sessions over an inclusive date range."""

import argparse
from dataclasses import asdict, dataclass
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import mkdtemp

from agent_gym import NoBars, SYMBOLS, historical_bars, momentum, replay


@dataclass
class Performance:
    decisions: int = 0
    entries: int = 0
    exits: int = 0
    wins: int = 0
    losses: int = 0
    gross_points: float = 0
    peak_points: float = 0
    max_drawdown_points: float = 0

    def record(self, step, realized):
        self.decisions += 1
        self.entries += step.action in ("buy", "sell")
        if realized is not None:
            self.exits += 1
            self.wins += realized > 0
            self.losses += realized < 0
        self.gross_points += step.reward
        self.peak_points = max(self.peak_points, self.gross_points)
        self.max_drawdown_points = max(
            self.max_drawdown_points, self.peak_points - self.gross_points
        )

    def report(self):
        return {
            **asdict(self),
            "breakeven": self.exits - self.wins - self.losses,
            "win_rate_pct": 100 * self.wins / self.exits if self.exits else None,
        }


def session(bars, total, trace):
    daily = Performance()
    entry = None
    for i, step in enumerate(replay(bars, momentum), 1):
        realized = None
        if step.action in ("buy", "sell"):
            entry = step.next_open
        elif step.action == "exit":
            realized = step.observation.position * (step.next_open - entry)
            entry = None
        daily.record(step, realized)
        total.record(step, realized)
        row = {
            "decision_bar": bars[i - 1].ts_event, "close": bars[i - 1].close,
            "action": step.action, "next_bar": bars[i].ts_event,
            "next_open": step.next_open, "next_close": bars[i].close,
            "position": step.position, "reward": step.reward,
            "equity": step.equity, "realized_points": realized,
        }
        trace.write(json.dumps(row, allow_nan=False) + "\n")
    return {**daily.report(), "bars": len(bars), "final_position": step.position}


def practice(symbol, start, end, output):
    if symbol not in SYMBOLS or start > end:
        raise ValueError("Expected a supported symbol and start <= end")
    total = Performance()
    sessions, skipped = [], []
    directory = None
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        try:
            bars = historical_bars(symbol, day)
        except NoBars:
            skipped.append(day.isoformat())
            continue
        if directory is None:
            output.mkdir(parents=True, exist_ok=True)
            directory = Path(mkdtemp(prefix=f"{symbol}-{start}-{end}-", dir=output))
        path = directory / f"{day}.jsonl"
        with path.open("x") as trace:
            result = session(bars, total, trace)
        sessions.append({"date": day.isoformat(), "trace": path.name, **result})
    if not sessions:
        raise ValueError("No bars found in the requested range")
    report = {
        "version": 1, "policy": "momentum", "symbol": symbol,
        "start": start.isoformat(), "end": end.isoformat(),
        "skipped_dates": skipped, "sessions": sessions, "total": total.report(),
    }
    pending = directory / "summary.tmp"
    pending.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    summary = directory / "summary.json"
    pending.rename(summary)
    return summary, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", choices=SYMBOLS, required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "practice_runs")
    args = parser.parse_args()
    try:
        summary, report = practice(**vars(args))
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    print(f"{len(report['sessions'])} sessions, {len(report['skipped_dates'])} empty dates")
    print(json.dumps(report["total"], indent=2))
    print(f"Saved {summary}")


if __name__ == "__main__":
    main()
