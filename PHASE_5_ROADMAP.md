# Phase 5 · Agent practice and evaluation

[Project overview](README.md) · [Alpha Lab roadmap](PHASE_4_ROADMAP.md) · [Run the prototype](PHASE_5A.md)

Phase 4 evaluates strategies. Phase 5 asks a different question. Given only the information available at a decision point, how consistently does a person or policy follow a trading plan?

5A and 5B.1–5B.2 work offline. 5B.3 adds opt-in Claude Pro and Codex probes. The remaining milestones are proposals. Each row describes evidence needed to demonstrate the feature.

| Phase | Scope | Demonstration |
| --- | --- | --- |
| [5A](PHASE_5A.md) | Offline blind replay · implemented | Replay synthetic or historical bars, test future-price isolation and save multi-day momentum traces with daily and combined metrics. |
| [5B](#phase-5b) | Model decisions and simulated execution · in progress | Validate structured responses, record model and prompt versions, handle timeouts, and test rejected proposals against existing paper risk rules. |
| 5C | Human and agent comparison | Collect decisions independently on the same unseen session and reveal differences after both finish. |
| 5D | Benchmark suite | Compare policies against fixed baselines on held-out sessions, reporting drawdown, violations, costs and variation across runs. |
| 5E | Coaching and memory | Link feedback to specific decisions and verify that held-out results cannot leak into later benchmark prompts. |
| 5F | Multiple agents | Measure whether an additional reviewer improves decisions enough to justify the latency and cost. |
| 5G | Failure drills | Inject stale data, missing bars and model outages. Verify safe stops and reproducible recovery. |
| 5H | Extended paper evaluation | Review repeated shadow sessions under predefined criteria with explicit operator approval for each handoff. |

All phases stay within simulation and paper research. Keep model outputs untrusted, risk limits under deterministic control and operator approvals explicit. Phase 5 grants no additional MCP permissions and introduces no brokerage connectivity.

## Phase 5B

The [provider interface](backend/agent_provider.py) and [scripted mock](backend/mock_agent_provider.py)
are implemented. The practice CLI still runs its rule-based policy. No model service,
credentials, network access or local inference hardware are required for these tests.

| Slice | Deliverable | Evidence |
| --- | --- | --- |
| 5B.1 · implemented | Provider interface | Two independent implementations accept the same immutable observation and prompt version. Replies identify the model and distinguish unknown usage from zero. |
| 5B.2 · implemented | Offline mock | Replay scripted replies, malformed text, timeouts and rate limits. Reject unknown providers and models. Stop on script exhaustion. |
| 5B.3 · implemented | [Claude Pro probe](backend/claude_provider.py) | Check direct subscription login and require manual confirmation of disabled usage credits. Return one raw model reply without execution. |
| 5B.3b · implemented | [Codex probe](backend/codex_provider.py) | Require ChatGPT login and request one schema-constrained reply on the same five MES bars. |
| 5B.4 | Market context and setup detection · [MNQ structure implemented through 5B.4d](#mnq-market-structure) | Compute features from completed bars only. Record why the detector requested or skipped a decision. Test against future-price changes. |
| 5B.5 · action, stop and reason implemented | [Decision validation](#full-day-run) | Parse a common schema and reject malformed or incompatible proposals before simulation. Target and confidence remain planned. |
| 5B.6 · implemented | [Deterministic risk](#full-day-run) | Apply existing paper risk checks and fixed sizing outside the model. Test rejected proposals and next-open fills. |
| 5B.7 · request cap implemented | Usage and budgets | Require request caps and a zero-dollar default before automated runs. Stop on uncertain billing or exhausted allowances. Never fall back to paid access. |
| 5B.8 | Checkpoints and recovery | Persist replay position, pending decision and usage. Resume after confirmed reset without duplicating decisions or fills. Handle weekly limits and unknown reset times. |
| 5B.9 · logs implemented | Decision logs and evaluation | Record input, model and prompt versions, validation and risk outcomes, latency, tokens and cost when available. Exclude secrets. |
| 5B.10 | End-to-end verification | Run a blind simulated episode, reconcile fills and metrics, and demonstrate safe stops on provider failures. |

### Provider boundaries

Select one provider and model per run and keep them fixed across restarts. Future
adapters may support subscription sign-in, API keys, AWS IAM or local endpoints.
Keep authentication and vendor SDKs inside adapters. Store secrets outside Git
and run records. A new provider should pass the same contract tests without
changes to replay or risk logic. Paid access requires explicit authorization.

The offline selector accepts only `Model("mock", "scripted-v1")`. The mock consumes
one outcome per call and records the requests in memory. Replies are raw test
data. The mock neither interprets decisions nor places orders. Only pass the
pre-decision observation to an adapter, never the replay step or outcome log.
Cross-model comparisons on held-out sessions belong to 5D.

Run the [contract tests](backend/test_agent_provider.py) and replay checks from the repository root.

```bash
(cd backend && ./venv/bin/python -m unittest test_agent_sessions test_codex_provider test_claude_provider test_agent_provider test_agent_gym test_agent_history test_agent_practice)
```

### Optional Claude Pro connectivity check

The [offline adapter tests](backend/test_claude_provider.py) mock the CLI.
For a live check, first verify usage credits are disabled in Claude Settings
under Usage. This setting is operator-confirmed and cannot be inferred from
the login check. Each invocation consumes subscription allowance.

```bash
backend/venv/bin/python backend/claude_provider.py --confirm-credits-off --model sonnet
```

The probe sends the first five MES bars from January 3, 2024, with a flat
position and zero equity, to Claude Code in safe mode with tools disabled.
The adapter drops inherited API credentials and checks for a first-party
Claude Pro login. It makes one prompt invocation without application retries.
The result is unvalidated text. The model name is the requested alias and
cost remains unknown because token estimates do not verify billing.

### Optional Codex connectivity check

The [Codex tests](backend/test_codex_provider.py) run offline. Before a live
probe, check available ChatGPT usage and paid credit settings. Login status
does not verify billing. Each invocation starts a fresh, ephemeral Codex CLI
session in a temporary directory with read-only sandboxing, user config
ignored and inherited API keys excluded.

```bash
backend/venv/bin/python backend/codex_provider.py --allow-probe
```

The probe uses the CLI default model and returns a proposed action and reason.
It does not execute the action. Model versions are unpinned, so this is a
connectivity check only.

### MNQ cash session replay

5B.4b adds a standalone [session loader](backend/agent_sessions.py) and
[fixture tests](backend/test_agent_sessions.py). Install backend requirements
and use the local MNQ archive for the following offline check.

```bash
backend/venv/bin/python backend/agent_sessions.py --date 2024-01-03
```

The analysis window follows the NYSE cash calendar, including holidays and
early closes. MNQ can trade outside this window. The archive stores minute
starts in New York wall time. Each event is available at its timezone-aware
end. A normal day yields 390 minutes, 78 five-minute bars and 26 fifteen-minute
bars. The first five-minute bar is available at 09:35 Eastern. Aggregation
starts fresh each day. The existing Phase 5A calendar-day CLI is unchanged.

Closed dates yield no events. On scheduled days a missing or out-of-order
minute raises `SessionGap` at the first discontinuity. Stop that session and
report it as incomplete. Never fill a gap using the following session.

The local 2024 archive yielded 245 complete full days and three complete
short days. March 15, June 21, September 20 and December 20 each jumped from
Friday 09:29 to Sunday 18:00. The stored continuous symbol lacks individual
contract IDs, so the precise rollover cause cannot be verified here.

### MNQ technical indicators

5B.4c adds [offline indicators](backend/agent_indicators.py). Run
`backend/venv/bin/python backend/agent_indicators.py --date 2024-01-03`
to print the closing snapshot. Iterate over `mnq_indicators(day)` for one
snapshot per completed minute. Five- and fifteen-minute values retain their
own bar timestamps until the next close and are absent before the first close.

Each timeframe resets at the cash open and computes SMA and EMA (9 and 21),
ATR and RSI (14), and volume-weighted typical price using that timeframe's
bars. Unavailable values are null. VWAP needs positive cumulative volume.
ATR starts on bar 15. The existing RSI kernel publishes its first smoothed
value on bar 16, omitting the seed. A 210-minute day has only 14 fifteen-minute
bars, so RSI, ATR and both 21-bar averages stay unavailable on that timeframe.
Session gaps propagate to the caller. No setup detection or model calls run.

### MNQ market structure

5B.4d adds [market structure](backend/agent_structure.py) and
[replay tests](backend/test_agent_structure.py). Print the closing snapshot with
`backend/venv/bin/python backend/agent_structure.py --date 2024-01-03`.
Iterate over `mnq_structure(day)` for a snapshot at each cash minute close.
Each frame carries its source indicators and candle, label, reason and window
bounds. Five- and fifteen-minute frames are absent until their first close,
then held unchanged between closes. Session gaps still stop replay.

Each timeframe compares the high and low of its latest five completed bars
with those of the preceding five. Both windows advance one bar per close.
These are rolling extremes, not pivots confirmed by future bars.

| Label | Rule |
|---|---|
| warming_up | Fewer than ten bars, or EMA9 or session VWAP unavailable |
| uptrend | Both extremes rose and the close exceeds both EMA9 and VWAP |
| downtrend | Both extremes fell and the close is below both EMA9 and VWAP |
| range | The recent window fits inside the previous bounds, including equality |
| mixed | All other cases, including unconfirmed direction and expanding ranges |

The earliest labels after warm-up are at 09:40, 10:20 and 12:00 Eastern
for 1m, 5m and 15m respectively. Each session starts fresh. These rules are
initial descriptive heuristics. Setup detection and predictive evaluation
remain separate milestones.

### Full-day run

The [day runner](backend/agent_day.py) connects the MNQ snapshots, a provider,
the [decision format](backend/agent_decision.py) and the paper risk checks.
Its command uses scripted replies and calls no model.

```bash
backend/venv/bin/python backend/agent_day.py --date 2024-01-03
backend/venv/bin/python backend/agent_day.py --date 2024-01-03 --at 09:35=buy@16580 --at 10:10=exit
```

- The provider is asked every 5, 15 or 30 minutes and answers with an action
  (buy, sell, hold or exit), a stop price and a reason. It sees the time of
  day, completed bars, indicators, structure, its position and earlier trades.
  The date is withheld.
- Every entry needs a stop, which can later move closer but never away. Stops
  are checked against each minute's high and low. They fill at the stop, or at
  the open when price jumps past it, plus half the spread. Real fills in a fast
  minute could be worse.
- The [news schedule](backend/agent_events.py) lists Fed decisions, CPI and
  jobs reports from June 2025 to May 5, 2026. It gives times, never results.
  Outside that range it is null, so missing coverage never looks like a quiet day.
- A reply that fails to parse places no order. The paper runner's pre-trade
  checks block trades that conflict with the position or exceed the size cap.
- Orders fill at the next minute's open, at the synthetic bid or ask. Fees
  default to the app's $5 round trip, charged per contract.
- Loss limits come from the chosen prop-firm preset and are checked at each
  minute's close, so a breach inside a minute can go unseen. A breach, provider
  failure or exhausted request cap flattens at the next open and ends the run.
- Positions close with the session. After a data gap the last observed close
  is used, since no later price can be trusted.

Each run saves `log.jsonl` and `summary.json` in a new folder under
`backend/practice_runs/`. [Tests](backend/test_agent_day.py) cover fills, costs,
blocked trades, safe stops and changes to future prices.

### Many days with Claude

The [multi-day runner](backend/agent_days.py) sends the same views to Claude
through a Claude Pro login, then scores a trend rule, buy-and-hold and
sell-and-hold on the same days with the same costs. The rules use no stops.
Results are also split into days that closed above or below their open. Turn off paid extra usage first.

```bash
caffeinate -i backend/venv/bin/python backend/agent_days.py --days 5 --confirm-credits-off
backend/venv/bin/python backend/agent_days.py --report
```

- Claude is asked every 15 minutes, at most 25 times a day. It answers each
  question without memory of the previous ones.
- Days are full sessions from June to December 2025 in a fixed random order.
  2026 is left out so it can test a prompt that is no longer changing.
- Add `--only down` or `--only up` to even out a lopsided sample. The model is
  never told which kind of day it is trading.
- A usage limit stops the run. Two other failed days in a row also stop it.
  The same command continues later and restarts any unfinished day.
- Model, prompt, costs and rules are saved with the results. Changing one
  requires a new `--name`, so different setups are never mixed. Folders are
  named after the model and prompt version by default.

Add `--context` to also send the [bigger picture](backend/agent_context.py):
the previous day's high, low and close, the overnight range, up to 15 daily
candles and 30-minute candles since 18:00. It has its own prompt version and
folder, so the same days can be compared with and without it. The stored price
series jumps at each quarterly contract change, so older candles are dropped
and the first days after a change have little daily history.

Claude may have seen news about these sessions in training. Withholding the
date reduces that risk without removing it. [Tests](backend/test_agent_days.py)
run offline.

### Proposed MNQ research sequence

See [Trading methodology](TRADING_METHODOLOGY.md) for research questions
and validation criteria. Cash replay remains the baseline.

| Slice | Planned work |
|---|---|
| 5B.4d.1 | Extended-hours calendar, trading dates, breaks and holiday tests |
| 5B.4d.2–5 | 30m and daily bars, cross-session history, developing candles and indicator anchors |
| 5B.4d.6–9 | Historical wick reactions, significant opens, candle bodies and indicator interactions |
| 5B.4d.10–13 | Consolidation, session extremes, remaining time, events and evidence for entry locations |
| 5B.4e–g | Setup detection, observation construction and historical evaluation |
