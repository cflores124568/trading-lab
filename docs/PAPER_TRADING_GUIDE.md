# Paper Trading Operator Guide

This is the practical guide for Trading Lab's paper workflow. It explains what
to run, what to click and what state to expect. For how it works underneath, see
the [paper runner](PAPER_RUNNER.md) and [worker recovery](WORKER_RECOVERY.md).

Trading Lab remains paper-only. It does not connect to a broker, place real
orders, or consume Databento MBP-1 yet.

## Quick start

Run each process in a separate terminal, starting from the repository root.

```bash
# Terminal 1: create backend/.env if needed and start TimescaleDB
npm run bootstrap
```

```bash
# Terminal 2: start FastAPI
cd backend
./venv/bin/uvicorn main:app --reload
```

```bash
# Terminal 3: start the durable paper worker
cd backend
./venv/bin/python paper_runner_worker.py
```

```bash
# Terminal 4: start SolidJS
cd frontend
npm run dev
```

Open `http://localhost:3000`. The Vite server proxies `/api` requests to FastAPI
at `http://127.0.0.1:8000`.

If `trading_lab_paper_runner` is already running in Docker, do not also start a
local worker. Multiple workers are lease-safe, but the extra process makes local
operation harder to understand. Check with:

```bash
cd backend
docker compose ps
```

## The workflow

The current paper workflow is intentionally candidate-driven:

```text
Experiment -> Experiment run -> Promote -> Candidate
           -> Paper bot draft -> Paper session -> Historical paper runner
```

A normal saved backtest is analysis output. An experiment run can be promoted
because it carries the exact strategy configuration needed by the candidate and
paper runtime.

### 1. Produce a candidate

1. Open **Experiments**.
2. Create or open an experiment.
3. Run it over the intended symbol, interval, dates, parameters, and execution
   assumptions.
4. Review its completed runs.
5. Promote the run you want to evaluate.
6. Open **Candidates** and select the promoted candidate.

Promotion does not start paper execution. It only records that this exact run
is worth reviewing further.

### 2. Create the handoff and session

On the candidate detail page:

1. Find **Paper trading setup**. The empty **Paper Sessions** page links here
   directly with **Continue paper setup** once a candidate exists.
2. Click **Create Paper Bot Draft**.
3. Click **Mark paper bot ready**.
4. Click **Create Paper Session**.

Mark the paper bot ready before creating the session. A session created from a
draft bot remains in `draft` and cannot start until you click **Mark session
ready** on the session page. The paper bot and the paper session each have
their own ready state.

Trading Lab currently allows one durable paper session per candidate. If a
session already exists, the page shows **Open Paper Session** instead of
creating a second one.

### 3. Start safely in Shadow mode

On the paper-session detail page:

1. In **Paper Execution**, select **Shadow**.
2. Choose start and end dates that exist in the local candle database.
3. Leave the poll interval at `750 ms` unless you have a reason to change it.
4. Leave **Reset Cursor** off for a new session. Enable it only when deliberately
   rerunning an existing session from the beginning.
5. Check the window, mode, and cursor shown beside the button, then click
   **Start historical replay**.

The session shows `Queued` until the paper worker processes the first candle,
then `Running` with runner health `healthy` and policy mode `shadow`. Bars,
policy decisions, and scorecard counters will advance. Shadow decisions never
execute paper orders.

## Paper bot versus paper session

The names are similar, but they serve different purposes.

- **Paper bot draft:** the candidate-to-runtime configuration handoff. It carries
  symbol, interval, strategy parameters, and guardrails.
- **Paper session:** the durable runtime record. It owns the cursor, decisions,
  orders, fills, position, PnL, scorecard, events, and runner state.
- **Paper worker:** the background process that advances sessions whose durable
  status says they should run.

The candidate page's **Mark paper bot running** and **Mark paper bot stopped**
buttons only change handoff status. The paper-session page's **Start historical
replay** button queues historical candle processing with the window and mode
shown beside it. A new session created from a running bot handoff is ready and
idle until explicitly started.

## Policy modes

### Shadow

- Generates versioned policy decisions.
- Builds the shadow scorecard.
- Does not execute proposed orders.
- Best first mode for every new candidate.

### Approval Required

- Generates decisions normally.
- Pauses before a position-changing action.
- Requires **Approve & Execute** or **Reject** on the session page.
- Persists the pending decision across restarts.
- Resolves the specific decision shown on screen. Approval and all execution
  effects commit together; a failed attempt can be retried without duplicate
  fills. Repeating the same outcome returns current session state.
- Returns a conflict if the proposal changed or was resolved with the opposite
  outcome. Refresh the session before taking another action.

API callers must send `decision_id` with `approved` to the resolution endpoint.
Deploy the matching frontend and API together for this request-contract update.

### Autonomous Paper

- Sends eligible decisions through the pre-trade risk gate.
- Executes only approved simulated actions against the paper book.
- Pauses when risk blocks an action.
- Never places a real brokerage order.

## Session status and runner health

The **Paper Sessions** page is the operating index. It shows every durable
session, newest updates first.

Session status describes allowed runtime state:

| Status | Meaning |
| --- | --- |
| `draft` | Handoff is incomplete; runner cannot start. |
| `ready` | Session is configured and may start. |
| `running` | Durable intent says the worker should advance it. |
| `paused` | State is preserved and the worker must not advance it. |
| `stopped` | Explicitly stopped; reopen to `ready` before starting again. |
| `failed` | A runner or guardrail error requires inspection. |

Runner health summarizes what the historical runner last reported:

| Health | Meaning |
| --- | --- |
| `healthy` | Runner mode is active. |
| `paused` | Runner is intentionally paused. |
| `quiet` | Run completed and its parity check passed. |
| `drift` | Completed run has a parity mismatch. |
| `observed` | Historical work exists, but the runner is not active now. |
| `failed` | Runner reported an error. |
| `idle` | No bars have been processed. |

Refresh the list after changing a session if its card has not updated yet.

Start, pause, stop, fail/reopen, and kill-switch controls save session status,
runner intent, lease changes, and audit records together. A failed request leaves
the previous state intact. **Start with saved settings** and **Resume with saved
settings** set status to `running`: they apply the same safety guards as **Start
historical replay** but use the saved window, policy mode, and cursor, ignoring
unsaved edits in the replay form. New sessions save `autonomous_paper` until a
replay is started in another mode. Pause and
stop retain the paper position and resting orders. Resetting the kill switch
leaves the session inactive until an explicit start.

## What a paper session supports

Each session inherits its candidate's symbol, interval, strategy, parameters,
prop-firm rules, and execution assumptions. The session detail page supports:

- historical start/end windows, start, pause, and manual bar stepping;
- durable cursor reset;
- shadow, approval-required, and autonomous-paper policy modes;
- policy decision traces and shadow scorecards;
- pre-trade risk results and hard guardrails;
- an emergency paper kill switch;
- synthetic bid/ask execution and position marking;
- market, resting, replace, cancel, exit, and flatten simulations;
- positions, PnL, closed fills, active orders, and execution analytics;
- append-only session events and operator notes.

The source-neutral BBO/trade event layer is backend-only until the MBP-1 adapter
exists. There is no live-feed button in the frontend yet.

## Persistence and shutdown protocol

Paper state is stored in PostgreSQL's Docker `pgdata` volume. Quitting Docker,
restarting the computer, rebuilding a container, `docker compose stop`, and a
normal `docker compose down` preserve it.

Do not use `docker compose down -v`, delete the `pgdata` volume, or reset Docker
Desktop's data unless you intentionally want to erase the local database.

Before routine shutdown:

1. Open **Paper Sessions**.
2. Pause every session marked `running`.
3. Confirm each one shows `paused`.
4. Stop the worker/API or quit Docker.

If Docker stops while a session remains `running`, the worker can resume it
after restart because running intent and the cursor are durable. This is
expected recovery behavior.

Durable worker bars now commit their state and events together after checking
the current lease and session version. A worker that loses its lease rolls
back its tentative bar. If a concurrent control request reports that the
session changed (HTTP 409), refresh the session and retry the action.

When deploying this version, restart the API and paper worker together. The
schema helper adds an internal version counter to existing sessions; all
writers must run the matching code. This update does not start or resume any
sessions by itself.

## MCP and Codex

The `trading_lab` MCP server provides read-only candidate/session inspection and
one narrow audited note operation. Useful requests include:

- “List my paper sessions and identify anything running.”
- “Inspect this session's scorecard and latest policy decisions.”
- “Explain why this session is paused or failed.”
- “Add this operator note with idempotency key `review-2026-07-19-v1`.”

MCP cannot start a runner, resolve an approval, execute an order, or mutate the
kill switch. Those controls remain in the application/API safety boundary.

## Troubleshooting

### The frontend loads but data does not

Confirm FastAPI is running on port 8000 and TimescaleDB is healthy.

### Start historical replay is disabled or rejected

Confirm that:

- the session is `ready` or `paused`;
- the kill switch is not engaged;
- no approval decision is pending;
- the date range is valid and has local candle data;
- PostgreSQL and the paper worker are running.

### The session says running but bars do not move

Check `docker compose ps`, the session's runner error, and the worker logs. A
running session needs one healthy worker able to acquire its lease.

### I want a completely new paper session

Promote a different experiment run to a new candidate. The current model is one
paper session per candidate rather than multiple disposable sessions attached
to the same candidate.

## Strategies from Alpha Lab

A strategy validated in [Alpha Lab](ALPHA_LAB.md) reaches paper trading through
its own handoff on the campaign screen. The handoff creates a candidate, a paper
bot draft and a draft session. It does not start anything. Complete the normal
candidate review and paper bot steps before running it.

These sessions start in shadow mode. Autonomous mode is blocked while evidence
is being collected, and approval mode unlocks after enough shadow observations
and decisions. Refresh the evidence in Alpha Lab, then pause the session before
recording the final outcome. A qualified result does not authorize live trading.

The Alpha Lab search worker is a separate process with its own leases. It cannot
create candidates, sessions or orders.
