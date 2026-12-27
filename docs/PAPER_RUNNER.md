# How the paper runner works

The paper runner replays historical bars through a strategy, checks each
proposed trade against risk rules and simulates the fills. It never connects to
a broker. To operate it, use the [paper trading guide](PAPER_TRADING_GUIDE.md).
For crashes and competing workers, see [worker recovery](WORKER_RECOVERY.md).

## Matching the backtest engine

A paper run over the same bars should produce the same trades as a backtest.
These rules keep the two comparable:

- **End of window:** any open position closes at the last candle's close.
- **Costs:** open positions are marked net of commission, so the equity curve
  matches the backtest engine. Commission is realized on exit.
- **Neutral signal:** a flat signal marks an open position. It does not close it.
- **Limit breach:** a hard daily-loss or drawdown breach fails the runner,
  keeps the session for inspection and stops the loop.
- **Errors:** database, bar-data and signal errors fail immediately. They are
  not treated as pauses.
- **Candidate status:** start, pause, completion and failure all update the
  linked candidate.

### Pricing and equity history

New paper sessions use `pricing_model=per_tick`. The price move divided by
`tick_size` gives ticks. Multiplying by `tick_value` and contract count gives
gross P&L for a long position. Shorts reverse the sign. Commission is a
round-trip rate per contract. A trade records the total. An approved
autonomous entry uses the whole contract count in its risk assessment.

Existing sessions keep the `legacy` pricing model. Their stored multiplier
applies to full points, and commission applies once per position. This keeps
historical values and open positions on their original basis. Use a fresh
session for comparisons under the new model.

Paper sessions retain ordered `equity_observations` alongside the numeric
curve. Each records market time, equity and whether the balance is initial,
marked or realized. A final close preserves the preceding mark even when
both occur at the same bar time. The first market event anchors the initial
balance. For daily loss, a new day's first observation is measured against
the previous balance.

Missing, misaligned or backward observation history leaves the MFFU
drawdown verdict incomplete. No times are inferred for old marks. The
runner's hard-stop rule still requires a confirmed breach.

### Comparing runs

The parity check compares a completed run with the backtest:

| Measure | Allowed difference |
| --- | --- |
| Trade count | 0 |
| Total PnL | $0.01 |
| Max drawdown | 0.0001 |
| Win rate | 0.0001 |
| Actions on a repeated run | None |

A comparison is only valid when both cover the same window.
[Tests](../backend/test_paper_runner_phase_3b.py) cover `ma_crossover`,
`ema_crossover`, `rsi_overbought` and `bollinger_bands` through warmup, flips,
quiet stretches and window ends, plus pause, restart, cleanup and a long run.

## Policy modes

| Mode | What happens to a proposed trade |
| --- | --- |
| `shadow` | Recorded and scored, never executed |
| `approval_required` | The runner pauses until a person approves or rejects it |
| `autonomous_paper` | Executed on the paper book if the risk checks pass |

`autonomous_paper` is the default for existing sessions. Approval mode still
applies updates that are not orders, such as marks. A pending decision is saved
with the session, survives a restart and blocks the runner until resolved.

The [risk checks](../backend/services/paper_risk_service.py) are separate from
the policy that proposes trades. They cover position and order limits, stale
data, session hours and the kill switch. See the
[decision record](adr/003-independent-risk.md).

## Approving a trade exactly once

A resolution request must send the displayed `decision_id` with `approved`. An
old ID cannot resolve a newer proposal.

The API locks the session row and uses one PostgreSQL transaction for the
execution, the cleared proposal, the receipt, the lease change and the audit
records. A crash before commit rolls back all of it. Receipts and execution
events have deterministic IDs, so a retry can recognize finished work.

- Repeating the same outcome returns the current state without trading again.
- Sending the opposite outcome returns HTTP 409.
- Execution evidence without a receipt is held for inspection and is not
  executed again.

Tests cover concurrent requests, stale IDs, retries, rollbacks and forced
process exits. The PostgreSQL cases need an isolated database and never fall
back to the application database:

```bash
cd backend
./venv/bin/python -m unittest test_paper_approval_resolution test_paper_policy
PAPER_FENCING_TEST_DSN='<isolated PostgreSQL DSN>' ./venv/bin/python -m unittest test_paper_approval_resolution
```

## Market events

Sessions also accept bid/ask quotes and trades in a format that does not depend
on the data provider. The
[event service](../backend/services/paper_market_event_service.py):

- identifies a stream by source, publisher and instrument
- ignores duplicates and rejects stale events
- records sequence gaps and marks data quality as degraded
- quarantines locked or crossed quotes without replacing the last good one
- rounds prices to the instrument's tick and requires UTC timestamps

Applying an event only updates market state. It does not run a policy, fill an
order or advance the runner. A live Databento MBP-1 adapter is not built yet. It
should translate records into `PaperBBOEvent` and `PaperTradeEvent`, then call
`apply_paper_market_event` so these rules still apply.
