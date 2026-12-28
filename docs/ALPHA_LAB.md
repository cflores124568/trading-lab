# Alpha Lab

Searching enough strategy settings will always turn up a good-looking backtest.
Alpha Lab makes a result survive tests it was not tuned on, and keeps every
failed attempt on record.

```text
Search on development data -> walk-forward validation -> freeze the finalist
  -> one look at the holdout -> manual promotion -> paper trading in shadow mode
```

A strategy that passes is a research candidate, not proof of profit.

## Safety boundary

These limits apply to all Alpha Lab work:

- No broker connection or real-money orders.
- No automatic promotion, and no automatic creation or start of a paper session.
- No MCP tools that run sessions, approve trades, change candidates or touch
  the kill switch.
- No changes to the [paper runner's](PAPER_RUNNER.md) policy, risk, approval or
  execution rules.
- Existing paper sessions stay as they are unless the operator names one.
- No destructive changes to `backend/data/`, PostgreSQL state or Docker volumes.
- Results are called finalists, validated candidates or rejected. Never
  guaranteed.

## Campaigns and data splits

A campaign covers one symbol, interval and time window. Its bars are split in
order into development, validation and holdout sections. No bar belongs to two
sections. Creation fails if a section would be empty or timestamps are
duplicated or out of order. A campaign can hold up to 2,000,000 bars.

Each trial is identified by a SHA-256 fingerprint of its campaign, strategy,
parameters, execution settings and seed. Submitting the same trial again returns
the original. Failed trials stay in the ledger with their error. A database
trigger blocks edits and deletions in the campaign audit log.

## Unattended search

The [research worker](../backend/services/research_search_worker.py) searches a
finite parameter grid on development data only.

- Plans run in a stable order until the grid, trial budget or time budget ends.
  Pausing or restarting does not extend the time budget.
- Each campaign has a PostgreSQL lease with heartbeats and takeover, like the
  [paper worker](WORKER_RECOVERY.md).
- A trial, its audit event and the search position commit together, so an
  interrupted search resumes without losing or repeating saved work.
- Each pass runs at most one trial per campaign, so a large search cannot block
  the others.

```bash
cd backend
./venv/bin/python research_search_worker.py
./venv/bin/python research_search_worker.py --healthcheck
```

Docker Compose runs it as `research_worker`.

## Validation

Validation takes two to twelve walk-forward folds. Training must start in
development and end before its test. Test windows stay inside validation, in
order and without overlap. Every fold reports results at 1x, 1.5x and 2x
transaction costs. The evidence is supplied by the caller. The search worker
does not validate or freeze anything itself.

A trial must pass all six gates:

- enough folds reach the minimum trade count
- the median fold makes money at normal costs
- the worst fold stays within the drawdown limit
- the median fold still makes money at 2x costs
- at least two neighboring parameter sets avoid a sharp drop
- at least half of the market regimes have positive median PnL

The 0–100 robustness score explains the result and cannot override a failed
gate:

| Component | Points |
| --- | ---: |
| Consistency across folds and regimes | 30 |
| Resilience to higher costs | 25 |
| Worst-fold drawdown | 20 |
| Stability of neighboring parameters | 15 |
| Concentration by symbol and interval | 10 |

Campaigns with 20 and 100 trials show stronger warnings about selection risk.
These are plain warnings, not a Deflated Sharpe Ratio or another named
statistic. Any named statistic added later needs a cited primary source and
tests for its assumptions.

## The holdout

A passing trial is frozen before anyone sees its holdout result. That result can
be recorded once, is shown separately and never changes the validation ranking.

## Search execution settings

Search uses the backtest run configuration, including stops, targets and
sizing. Unsupported keys fail validation. Tick size and dollars per tick
come from the selected contract. If an older plan supplies conflicting
terms, the trial fails with the expected value. Review the settings before
queuing a fresh campaign. Historical trials keep their original results.

## Agent-proposed strategies

An outside agent can propose a strategy with its rationale. Proposals are
treated as untrusted input:

- Only `ma_crossover`, `ema_crossover`, `rsi_overbought` and `bollinger_bands`
  are allowed, with fixed parameter bounds. Unknown or invalid values fail.
- Every attempt that reaches the service is saved as accepted, rejected,
  duplicate, near-duplicate or over budget.
- Execution settings come from the campaign. The agent cannot set those or any
  risk rules.
- An accepted proposal does not run until a person starts it. Queued or running
  campaigns must be paused first.

Budget and duplicate checks repeat under a PostgreSQL lock, so simultaneous
proposals cannot slip past them. A near-duplicate is within 10% of an accepted
proposal across every parameter's allowed range. No model provider or
autonomous proposal loop is included.

## Promotion and paper qualification

Promotion is manual and needs a written rationale, a frozen finalist and every
validation gate passed. It does not create a paper session.

A separate step hands a finalist that passed its holdout to paper trading. It
creates one candidate, one paper bot draft and one draft session. The session
starts in shadow mode and stays stopped until the operator finishes the normal
review. Approval mode unlocks after enough shadow observations and decisions.
Autonomous mode stays blocked while evidence is being collected.

Refreshing the evidence compares observed trade and risk-block rates with the
expected range. The final decision requires a paused session and a rationale,
and cannot be changed later. `qualified` also requires every evidence gate. It
does not authorize live trading.

## Using it

Open **Alpha Lab** at `/alpha-lab` to create a campaign, review its budget,
follow the search and inspect every trial. The [API spec](openapi.json) lists
the endpoints under `/api/research-campaigns`.
