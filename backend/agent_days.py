"""Trade many past MNQ days with Claude and compare it with simple rules.

Run again with the same settings to continue. Finished days are never repeated.
"""

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import random
from tempfile import mkdtemp

from agent_day import CONTEXT_VERSION, DOLLARS_PER_POINT, FAR_STOP, PRESETS, PROMPT_VERSION, run_day
from agent_provider import Model, ProviderReply
from agent_sessions import ARCHIVE, SessionGap, mnq_session
from claude_provider import EFFORT, MODELS, ClaudePro

EVERY = 15
QUESTIONS = 390 // EVERY - 1
UNFINISHED = ("rate_limited", "provider_error")
# Keep 2026 unseen while the prompt is still changing.
START, END = date(2025, 6, 1), date(2025, 12, 31)

PROMPT = """You are trading one past session of MNQ (Micro E-mini Nasdaq-100 futures) in an offline simulation. No real money is involved.

Each message is everything you know: completed bars, indicators, market structure, scheduled news, your position, your trades so far and your P&L in dollars. You will not remember earlier messages. The session runs in New York time.

Your goal is the best net profit for the session after costs, without approaching a ${loss_limit:,.0f} loss.

Rules
- You trade {contracts} contract(s). One point is worth ${point:g} per contract.
- A round trip costs ${commission:g} per contract in fees, plus a spread of about 0.75 points.
- Orders fill at the next minute's open. You are asked once every {every} minutes.
- Every buy or sell needs a stop price. It is checked every minute between questions and can fill worse than its price in a fast move.
- When holding a position you may give a new stop that is closer to the price, never further away. Use null to keep the current one.
- Any open position closes when the session ends.
- scheduled_news lists today's major releases with minutes until each one, negative once passed. You are not told the results. Prices can jump both ways right after a release.
- position is 0 when flat, positive when long and negative when short.
- When flat, use buy to go long, sell to go short, or hold to wait.
- When in a position, use hold to keep it or exit to close it. Exit before reversing.
{context}- Trading is optional. Hold when there is no clear reason to act.

Reply with only a JSON object and nothing else:
{{"action": "buy, sell, hold or exit", "stop": price or null, "reason": "one or two sentences"}}"""

CONTEXT_PROMPT = """- bigger_picture covers full trading days from 18:00 to 17:00, including overnight. In daily_bars, days_ago 0 is today so far and 1 is the previous day. thirty_minute_bars cover completed windows since 18:00 last evening. Incomplete periods and history before a contract change are omitted. Sessions can close early.
"""


class Rule:
    """A free offline baseline that answers through the same interface as Claude, without stops."""

    def __init__(self, name, choose):
        self.model, self._choose = Model("rule", name), choose

    def request(self, decision):
        action = self._choose(decision.observation)
        return ProviderReply(self.model, json.dumps(
            {"action": action, "stop": FAR_STOP.get(action), "reason": "Fixed rule"}), 0, 0, 0)


def follow_trend(view):
    trend = {"uptrend": 1, "downtrend": -1}.get(view.fifteen.regime if view.fifteen else None, 0)
    if view.position:
        return "exit" if trend * view.position < 0 else "hold"
    return {1: "buy", -1: "sell", 0: "hold"}[trend]


def buy_and_hold(view):
    return "hold" if view.position else "buy"


def sell_and_hold(view):
    return "hold" if view.position else "sell"


BASELINES = {"trend": follow_trend, "buy_and_hold": buy_and_hold, "sell_and_hold": sell_and_hold}


def practice_days(start, end, seed, path=ARCHIVE):
    """Every complete full-length day in range, in a repeatable random order."""
    days = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        try:
            if sum(1 for _ in mnq_session(day, path)) == 390:
                days.append(day)
        except SessionGap:
            continue
    random.Random(seed).shuffle(days)
    return days


def day_move(day, path=ARCHIVE):
    """Points from the cash open to the cash close. Known only afterwards, so never shown to a model."""
    bars = [event.minute for event in mnq_session(day, path)]
    return bars[-1].close - bars[0].open


def only(days, kind, path=ARCHIVE):
    """Keep up or down days, in the same order, to even out a lopsided sample."""
    return [day for day in days if (day_move(day, path) > 0) == (kind == "up")]


def open_run(folder: Path, settings):
    """Refuse to mix results from different prompts, models, costs or rules."""
    folder.mkdir(parents=True, exist_ok=True)
    saved = folder / "settings.json"
    if not saved.exists():
        saved.write_text(json.dumps(settings, indent=2) + "\n")
    elif json.loads(saved.read_text()) != settings:
        raise ValueError(f"{folder} was started with different settings. Use a new --name")


def finished(folder: Path):
    return {p.parent.name: json.loads(p.read_text()) for p in sorted(folder.glob("????-??-??/summary.json"))}


def run_days(folder, days, count, make_provider, options, say=print):
    """Trade up to count new days. Stop at a usage limit or two failures in a row."""
    done, failures = finished(folder), 0
    for day in [d for d in days if d.isoformat() not in done][:count]:
        attempt = Path(mkdtemp(prefix=f"unfinished-{day}-", dir=folder))
        with (attempt / "log.jsonl").open("x") as log:
            def record(row):
                log.write(json.dumps(row, allow_nan=False) + "\n")
                log.flush()
            report = run_day(day, make_provider(), record, max_requests=QUESTIONS, every=EVERY, **options)
        (attempt / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        if report["status"] not in UNFINISHED:
            attempt.rename(folder / day.isoformat())
            failures = 0
            say(f"{day}  ${report['net_pnl']:>9,.2f}  {len(report['trades'])} trades  "
                f"{report['requests']} questions  {report['status']}")
            continue
        failures += 1
        say(f"{day}  unfinished, will restart next time. {report['detail']}")
        if report["status"] == "rate_limited" or failures == 2:
            say("Stopped. Run the same command later to continue.")
            return


def compare(results, options, path=ARCHIVE):
    """Score Claude and each baseline on exactly the same finished days."""
    groups = {"claude": list(results.values())}
    for name, choose in BASELINES.items():
        groups[name] = [run_day(date.fromisoformat(day), Rule(name, choose), lambda row: None,
                                max_requests=QUESTIONS, every=EVERY, path=path, **options)
                        for day in results]
    moves = {day: day_move(date.fromisoformat(day), path) for day in results}
    table = {}
    for name, reports in groups.items():
        net = [r["net_pnl"] for r in reports]
        table[name] = {
            "days": len(net), "net_pnl": round(sum(net), 2),
            "average_day": round(sum(net) / len(net), 2) if net else None,
            "best_day": max(net, default=None), "worst_day": min(net, default=None),
            "up_days": sum(m > 0 for m in moves.values()),
            "up_days_net": round(sum(r["net_pnl"] for r in reports if moves[r["date"]] > 0), 2),
            "down_days": sum(m <= 0 for m in moves.values()),
            "down_days_net": round(sum(r["net_pnl"] for r in reports if moves[r["date"]] <= 0), 2),
            "winning_days": sum(n > 0 for n in net),
            "trades": sum(len(r["trades"]) for r in reports),
            "fees": round(sum(r["fees"] for r in reports), 2),
            "stopped_out": sum(r.get("stopped_out", 0) for r in reports),
            "limit_hits": sum(r["status"] == "risk_limit" for r in reports),
            "invalid_replies": sum(r["outcomes"]["invalid"] for r in reports),
        }
    return table


def show(table, say=print):
    first = next(iter(table.values()))
    up, down = f"{first['up_days']} up days", f"{first['down_days']} down days"
    say(f"\n{'':14}{'days':>5}{'net':>12}{'per day':>11}{up:>14}{down:>14}{'worst day':>12}{'winning':>9}{'trades':>8}")
    for name, r in table.items():
        say(f"{name:14}{r['days']:>5}{r['net_pnl']:>12,.2f}{r['average_day']:>11,.2f}"
            f"{r['up_days_net']:>14,.2f}{r['down_days_net']:>14,.2f}{r['worst_day']:>12,.2f}{r['winning_days']:>9}{r['trades']:>8}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--days", type=int, help=f"New days to trade now, up to {QUESTIONS} questions each")
    mode.add_argument("--report", action="store_true", help="Compare finished days without asking Claude")
    parser.add_argument("--only", choices=("up", "down"),
                        help="Trade only days that closed above or below their open. The model is not told.")
    parser.add_argument("--confirm-credits-off", action="store_true",
                        help="Confirm paid extra usage is off in Claude settings")
    parser.add_argument("--name", help="Results folder under practice_runs, named after the model by default")
    parser.add_argument("--model", choices=[m for m in MODELS if "-" in m], default="claude-sonnet-5-6")
    parser.add_argument("--context", action="store_true",
                        help="Also show daily and 30-minute candles, overnight included")
    parser.add_argument("--contracts", type=int, default=1)
    parser.add_argument("--commission", type=float, default=5.0, help="Round trip dollars per contract")
    parser.add_argument("--preset", choices=sorted(PRESETS), default="mff_rapid_50k")
    parser.add_argument("--start", type=date.fromisoformat, default=START)
    parser.add_argument("--end", type=date.fromisoformat, default=END)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    if not args.report and (args.days < 1 or not args.confirm_credits_off):
        parser.error("Live runs need --days of at least 1 and --confirm-credits-off")
    rules = PRESETS[args.preset]
    options = {"rules": rules, "contracts": args.contracts, "commission": args.commission}
    prompt = PROMPT.format(loss_limit=rules["account_size"] * rules["max_drawdown"], point=DOLLARS_PER_POINT,
                           contracts=args.contracts, commission=args.commission, every=EVERY,
                           context=CONTEXT_PROMPT if args.context else "")
    version = CONTEXT_VERSION if args.context else PROMPT_VERSION
    settings = {"model": args.model, "effort": EFFORT, "prompt_version": version, "prompt": prompt,
                "every": EVERY, "contracts": args.contracts, "commission": args.commission,
                "preset": args.preset, "start": args.start.isoformat(), "end": args.end.isoformat(),
                "seed": args.seed}
    folder = Path(__file__).parent / "practice_runs" / (args.name or f"{args.model}-{version}")
    try:
        if args.report:
            if not finished(folder):
                raise ValueError(f"No finished days in {folder}")
            saved = json.loads((folder / "settings.json").read_text())
            options = {"rules": PRESETS[saved["preset"]], "contracts": saved["contracts"],
                       "commission": saved["commission"]}
        else:
            open_run(folder, settings)
            days = practice_days(args.start, args.end, args.seed)
            run_days(folder, only(days, args.only) if args.only else days, args.days,
                     lambda: ClaudePro(args.model, credits_disabled=True, max_requests=QUESTIONS,
                                       prompt=prompt, prompt_version=version),
                     {**options, "context": args.context})
        results = finished(folder)
        if results:
            table = compare(results, options)
            (folder / "comparison.json").write_text(json.dumps(table, indent=2) + "\n")
            show(table)
            print(f"\nSaved in {folder}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
