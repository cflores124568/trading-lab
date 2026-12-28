"""Run one MNQ cash session through a decision provider, with risk checks and costs.

This command uses scripted replies. See agent_days for Claude. Decisions see completed bars and fill at the
next minute's open. Stops can trigger on any later minute. Positions never carry
past the session.
"""

import argparse
from dataclasses import asdict, dataclass
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic

from agent_context import Background, BiggerPicture, ViewBar
from agent_decision import ACTIONS, InvalidDecision, parse_decision
from agent_events import Event, events_at
from agent_provider import DecisionProvider, DecisionRequest, ProviderError, RateLimited
from agent_sessions import ARCHIVE, Candle, SessionGap
from market_hours import cash_hours
from agent_structure import Structure, mnq_structure
from mock_agent_provider import ScriptedProvider
from routers.prop_firms import PRESETS
from schemas import PaperMarketObservation, PaperPolicyDecision, PaperPolicyMode
from services.execution_model import default_execution_config_for_symbol, synthetic_quote_for_bar
from services.paper_risk_service import assess_pretrade_risk
from services.prop_firm_eval import evaluate_prop_firm

PROMPT_VERSION = "day-v2"
CONTEXT_VERSION = "day-v4"  # Calendar-aware context with incomplete periods omitted.
DOLLARS_PER_POINT = 2.0
SPREAD = default_execution_config_for_symbol("MNQ")
SIGNALS = {"buy": 1, "sell": -1, "exit": 0}
FAR_STOP = {"buy": 1.0, "sell": 1_000_000.0}  # Effectively no stop.


@dataclass(frozen=True)
class Frame:
    regime: str
    reason: str
    ema9: float | None
    ema21: float | None
    vwap: float | None
    rsi14: float | None
    atr14: float | None


@dataclass(frozen=True)
class PastTrade:
    side: str
    entry_time: str
    entry_price: float
    exit_time: str
    exit_price: float
    pnl: float
    exit_cause: str


@dataclass(frozen=True)
class DayView:
    """Everything the model may see. The calendar date is withheld on purpose."""
    symbol: str
    time: str
    minutes_left: int
    position: int
    entry_price: float | None
    stop: float | None
    open_pnl: float
    day_pnl: float
    trades_today: tuple[PastTrade, ...]
    scheduled_news: tuple[Event, ...] | None
    five_minute_bars: tuple[ViewBar, ...]
    one: Frame
    five: Frame
    fifteen: Frame | None


@dataclass(frozen=True)
class ContextView(DayView):
    bigger_picture: BiggerPicture


def _frame(value: Structure | None) -> Frame | None:
    if value is None:
        return None
    i = value.indicators
    return Frame(value.regime, value.reason, i.ema9, i.ema21, i.vwap, i.rsi14, i.atr14)


def _quote(price: float, completed: Candle):
    """Bid and ask around a price. Spread widens using an already completed bar."""
    return synthetic_quote_for_bar(
        {"close": price, "high": completed.high, "low": completed.low}, **SPREAD)


class Account:
    """One position at a time. Open P&L is what closing now would pay after fees."""

    def __init__(self, rules, contracts, commission, opened):
        self.rules, self.contracts = rules, contracts
        self.fee = commission * contracts
        self.size = float(rules["account_size"])
        self.position = None
        self.trades = []
        self.equity, self.times = [self.size], [opened.isoformat()]
        self.open_pnl = 0.0

    @property
    def signed(self):
        if self.position is None:
            return 0
        return self.contracts if self.position["side"] == "buy" else -self.contracts

    @property
    def realized(self):
        return round(sum(t["pnl"] for t in self.trades), 2)

    def _close_at(self, quote):
        price = quote.bid if self.signed > 0 else quote.ask
        points = price - self.position["entry_price"]
        return price, round(points * self.signed * DOLLARS_PER_POINT - self.fee, 2)

    def fill(self, action, quote, when, cause, stop=None):
        if action == "exit":
            price, pnl = self._close_at(quote)
            self.trades.append({**self.position, "exit_time": when.isoformat(),
                                "exit_price": price, "commission": self.fee,
                                "pnl": pnl, "exit_cause": cause})
            self.position, self.open_pnl = None, 0.0
        else:
            price = quote.ask if action == "buy" else quote.bid
            self.position = {"side": action, "quantity": self.contracts,
                             "entry_time": when.isoformat(), "entry_price": price, "stop": stop}
        return price

    def mark(self, quote, when):
        self.open_pnl = self._close_at(quote)[1] if self.position else 0.0
        self.equity.append(round(self.size + self.realized + self.open_pnl, 2))
        self.times.append(when.isoformat())
        return evaluate_prop_firm(self.rules, self.trades, self.equity, self.size, self.times)


def _stop_problem(decision, position, quote):
    """Explain why a new or moved stop cannot be used, if it cannot."""
    long = decision.action == "buy" or position is not None and position["side"] == "buy"
    if long and decision.stop >= quote.bid or not long and decision.stop <= quote.ask:
        return f"Stop {decision.stop:g} is on the wrong side of the price"
    if decision.action == "hold" and (decision.stop < position["stop"]) == long \
            and decision.stop != position["stop"]:
        return f"Stop can only move closer. Kept {position['stop']:g}"
    return None


def _limit_hit(state):
    """Hard breaches, plus daily limits that pause the account instead of failing it."""
    limit = state["details"]["daily_loss_limit_amount"]
    if state["drawdown_breached"]:
        return "drawdown"
    if limit is not None and state["details"]["daily_loss_actual_loss"] > limit:
        return "daily loss"
    return None


def _violations(action, reason, model, version, account, state, candle, quote, max_contracts):
    """Ask the paper runner's own pre-trade checks for a verdict."""
    now = candle.end.isoformat()
    position = dict(account.position or {})
    bar = {k: getattr(candle, k) for k in ("open", "high", "low", "close")}
    observation = PaperMarketObservation(
        paper_session_id="agent-day", candidate_id="agent-day", symbol="MNQ", interval="1m",
        observed_at=now, bar_index=len(account.equity) - 2, bar=bar, signal=SIGNALS[action],
        current_position=position, guardrail_state=state)
    decision = PaperPolicyDecision(
        decision_id=f"agent-day-{now}", paper_session_id="agent-day",
        policy_name=f"{model.provider}/{model.name}", policy_version=version,
        policy_mode=PaperPolicyMode.AUTONOMOUS_PAPER, observed_at=now, signal=SIGNALS[action],
        actions=[action], action_label=action, rationale=reason, observation=observation,
        created_at=now)
    session = {
        "guardrail_state": state, "current_position": position,
        "last_quote": quote.as_dict(), "last_bar_time": now,
        "guardrails": {"max_position_size": max_contracts,
                       "autonomous_order_quantity": account.contracts},
    }
    return assess_pretrade_risk(session, decision, checked_at=now).violations


def run_day(day: date, provider: DecisionProvider, record, *, rules, max_requests: int,
            contracts=1, max_contracts=5, commission=5.0, every=5, context=False, path: Path = ARCHIVE):
    """Trade one session, passing each decision and fill to record() as it happens."""
    if every not in (5, 15, 30) or min(contracts, max_contracts, max_requests) < 1 or commission < 0:
        raise ValueError("Expected decisions every 5, 15 or 30 minutes and positive limits")
    window = cash_hours(day.year).get(day)
    if window is None:
        raise ValueError(f"Cash market closed on {day}")
    opened, closes = window
    cap = min(max_contracts, rules.get("max_micro_contracts") or max_contracts)
    account = Account(rules, contracts, commission, opened)
    version = CONTEXT_VERSION if context else PROMPT_VERSION
    background = Background(day, opened, path) if context else None
    status, detail = "completed", None
    order = cause = stop = last = None
    bars, requests, outcomes = [], 0, dict.fromkeys(("filled", "hold", "blocked", "invalid"), 0)

    def execute(action, quote, when, why):
        price = account.fill(action, quote, when, why, stop)
        record({"type": "fill", "time": when.isoformat(), "action": action, "price": price,
                "contracts": contracts, "cause": why, "day_pnl": account.realized})

    try:
        for minute, snapshot in enumerate(mnq_structure(day, path), 1):
            candle = snapshot.minute.indicators.bar
            if order:
                execute(order, _quote(candle.open, last), candle.start, cause)
                outcomes["filled"] += cause == "decision"
                order = None
                if status != "completed":
                    break
            if account.position:
                level, long = account.position["stop"], account.signed > 0
                if (candle.low <= level) if long else (candle.high >= level):
                    # A jump past the stop fills at the open, which is worse than the stop.
                    worst = min(level, candle.open) if long else max(level, candle.open)
                    execute("exit", _quote(worst, last), candle.end, "stop")
            last = candle
            if background:
                background.add(candle)
            if minute % 5 == 0:
                b = snapshot.five.indicators.bar
                bars.append(ViewBar(f"{b.end:%H:%M}", b.open, b.high, b.low, b.close, b.volume))
            quote = _quote(candle.close, candle)
            state = account.mark(quote, candle.end)
            if candle.end == closes:
                break

            limit = _limit_hit(state)
            if limit:
                status, detail = "risk_limit", f"Hit the {limit} limit"
            elif minute % every:
                continue
            elif requests >= max_requests:
                status, detail = "request_cap", f"Used all {max_requests} requests"
            else:
                held = account.position or {}
                past = tuple(PastTrade(t["side"], t["entry_time"][11:16], t["entry_price"], t["exit_time"][11:16],
                                       t["exit_price"], t["pnl"], t["exit_cause"]) for t in account.trades)
                view = DayView(
                    "MNQ", f"{candle.end:%H:%M}", int((closes - candle.end).total_seconds() // 60),
                    account.signed, held.get("entry_price"), held.get("stop"),
                    account.open_pnl, account.realized, past, events_at(candle.end), tuple(bars),
                    _frame(snapshot.minute), _frame(snapshot.five), _frame(snapshot.fifteen))
                if background:
                    view = ContextView(**vars(view), bigger_picture=background.view())
                row = {"type": "decision", "time": candle.end.isoformat(),
                       "prompt_version": version, "model": asdict(provider.model),
                       "view": asdict(view)}
                requests += 1
                started = monotonic()
                try:
                    reply = provider.request(DecisionRequest(view, version))
                    if reply.model != provider.model:
                        raise ProviderError("Reply came from a different model")
                except ProviderError as exc:
                    status = "rate_limited" if isinstance(exc, RateLimited) else "provider_error"
                    detail = f"{type(exc).__name__}: {exc}"
                    record({**row, "outcome": status, "detail": detail})
                else:
                    row.update(latency_seconds=round(monotonic() - started, 3), reply=reply.content,
                               input_tokens=reply.input_tokens, output_tokens=reply.output_tokens,
                               cost_usd=reply.cost_usd)
                    try:
                        decision = parse_decision(reply.content, account.signed)
                    except InvalidDecision as exc:
                        outcomes["invalid"] += 1
                        record({**row, "outcome": "invalid", "detail": str(exc)})
                        continue
                    row.update(action=decision.action, reason=decision.reason, stop=decision.stop)
                    problem = decision.stop and _stop_problem(decision, account.position, quote)
                    if decision.action == "hold":
                        outcomes["hold"] += 1
                        if problem:
                            row["detail"] = problem
                        elif decision.stop:
                            account.position["stop"] = decision.stop
                        record({**row, "outcome": "hold"})
                        continue
                    broken = _violations(decision.action, decision.reason, provider.model, version, account,
                                         state, candle, quote, cap)
                    broken += [problem] if problem and not broken else []
                    if broken:
                        outcomes["blocked"] += 1
                        record({**row, "outcome": "blocked", "detail": broken})
                    else:
                        order, cause, stop = decision.action, "decision", decision.stop
                        record({**row, "outcome": "approved"})
                    continue

            # Anything reaching here ends the run. Flatten at the next open first.
            if not account.position:
                break
            order, cause = "exit", status
    except SessionGap as exc:
        if status == "completed":
            status, detail = "data_gap", str(exc)
    if account.position:
        # No later bar exists to fill against, so use the last observed close.
        execute("exit", _quote(last.close, last), last.end,
                "session_end" if status == "completed" else status)

    peak = drawdown = 0.0
    for value in [*account.equity, account.size + account.realized]:
        peak = max(peak, value - account.size)
        drawdown = max(drawdown, peak - (value - account.size))
    return {
        "version": 1, "date": day.isoformat(), "symbol": "MNQ", "status": status,
        "detail": detail, "model": asdict(provider.model), "prompt_version": version,
        "rules": rules["name"], "contracts": contracts, "commission_per_contract": commission,
        "requests": requests, "outcomes": outcomes, "trades": account.trades,
        "stopped_out": sum(t["exit_cause"] == "stop" for t in account.trades),
        "wins": sum(t["pnl"] > 0 for t in account.trades),
        "losses": sum(t["pnl"] < 0 for t in account.trades),
        "fees": round(account.fee * len(account.trades), 2),
        "net_pnl": account.realized, "max_drawdown": round(drawdown, 2),
    }


DEMO = ("09:35=buy", "09:50=buy", "10:10=exit", "10:15=gibberish", "10:30=sell", "11:00=exit")


def scripted_replies(entries, day, every):
    """Turn HH:MM=action or HH:MM=action@stop into one reply per decision. Unlisted times hold.

    Entries without a stop get one too far away to trigger.
    """
    script = dict(entry.split("=", 1) for entry in entries)
    window = cash_hours(day.year).get(day)
    if window is None:
        raise ValueError(f"Cash market closed on {day}")
    opened, closes = window
    length = int((closes - opened).total_seconds() // 60)
    clock = [f"{opened + timedelta(minutes=m):%H:%M}" for m in range(every, length, every)]
    unknown = set(script) - set(clock)
    if unknown:
        raise ValueError(f"No decision happens at {', '.join(sorted(unknown))}")
    return [_scripted(script.get(time, "hold")) for time in clock]


def _scripted(text):
    action, _, stop = text.partition("@")
    if action not in ACTIONS:
        return text
    price = float(stop) if stop else FAR_STOP.get(action)
    return json.dumps({"action": action, "stop": price, "reason": "Scripted test reply"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--at", action="append", metavar="HH:MM=ACTION[@STOP]",
                        help="Fake reply at a decision time. Repeat for more. Any other text is sent as is.")
    parser.add_argument("--every", type=int, choices=(5, 15, 30), default=5, help="Minutes between decisions")
    parser.add_argument("--contracts", type=int, default=1)
    parser.add_argument("--max-contracts", type=int, default=5)
    parser.add_argument("--commission", type=float, default=5.0, help="Round trip dollars per contract")
    parser.add_argument("--max-requests", type=int, default=80)
    parser.add_argument("--preset", choices=sorted(PRESETS), default="mff_rapid_50k")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "practice_runs")
    args = parser.parse_args()
    try:
        provider = ScriptedProvider(scripted_replies(args.at or DEMO, args.date, args.every))
        args.output.mkdir(parents=True, exist_ok=True)
        folder = Path(mkdtemp(prefix=f"MNQ-day-{args.date}-", dir=args.output))
        with (folder / "log.jsonl").open("x") as log:
            def record(row):
                log.write(json.dumps(row, allow_nan=False) + "\n")
                log.flush()
                if row["type"] == "fill":
                    print(f"{row['time'][11:16]}  {row['action']:5} {row['price']:>9}  "
                          f"{row['cause']:14} day P&L ${row['day_pnl']:,.2f}")
                elif row["outcome"] in ("blocked", "invalid", "rate_limited", "provider_error"):
                    print(f"{row['time'][11:16]}  {row['outcome']:15} {row['detail']}")
            report = run_day(args.date, provider, record, rules=PRESETS[args.preset],
                             max_requests=args.max_requests, contracts=args.contracts,
                             max_contracts=args.max_contracts, commission=args.commission,
                             every=args.every)
        (folder / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({k: v for k, v in report.items() if k != "trades"}, indent=2))
    print(f"Saved {folder}")


if __name__ == "__main__":
    main()
