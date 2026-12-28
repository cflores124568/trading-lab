# AI trader

Can a model follow a trading plan when it only sees what a trader would have
seen at that moment? These command-line tools replay past sessions, ask for a
decision, apply risk checks and score the result against simple rules on the
same days.

Everything here is simulated. The research questions and validation rules are in
[market research](MARKET_RESEARCH.md). What comes next is on the
[roadmap](../ROADMAP.md).

## Try it without any setup

From the repository root with Python 3.10+:

```bash
python3 backend/agent_gym.py --play  # choose each action
python3 backend/agent_gym.py         # watch a fixed momentum rule
python3 backend/agent_gym.py --jsonl # one JSON record per decision
```

This uses eight made-up bars. When flat, choose `buy`, `sell` or `hold`. When
holding, choose `hold` or `exit`.

```text
Bar  Close  Action  Next open  Position  Reward  Total
  1    101  hold          101        +0      +0     +0
  2    103  buy           105        +1      +1     +1
  3    106  hold          106        +1      -2     -1
  4    104  exit          103        +0      -1     -2
```

At bar 2 the rule sees a close of 103 but buys at the next open, 105. At bar 4
it asks to exit at 104 and gets 103. The full run ends at -3 points before
costs. That gap between deciding and filling is what the replay is built to
show.

The policy receives completed bars, its position and its points so far. The next
bar is withheld. Adding to a position or reversing without an exit is rejected.

## Replay historical minutes

With backend dependencies and local market data:

```bash
backend/venv/bin/python backend/agent_gym.py --symbol MES --date 2024-01-03
backend/venv/bin/python backend/agent_practice.py --symbol MES --start 2024-01-02 --end 2024-01-07
```

The second command runs the momentum rule over a date range and saves a log per
day plus `summary.json` under `backend/practice_runs/`. Both read calendar days
as stored, without session alignment, and report points before costs. Each day
starts flat. Dates without data are listed in `skipped_dates`. The logs contain
outcomes, so keep them out of any policy's input.

## What the model sees

The full-day tools use MNQ and the New York cash session.

- **[Sessions](../backend/agent_sessions.py):** follow the NYSE calendar,
  including holidays and early closes. Each bar becomes available when it ends.
  A missing minute stops the session instead of borrowing a later price.
- **[Indicators](../backend/agent_indicators.py):** SMA and EMA (9 and 21), ATR
  and RSI (14) and VWAP on 1, 5 and 15-minute bars, reset at the open. Values
  that are not ready yet are null.
- **[Market structure](../backend/agent_structure.py):** compares the high and
  low of the last five bars with the five before them.

| Label | Rule |
|---|---|
| `warming_up` | Fewer than ten bars, or EMA9 or VWAP unavailable |
| `uptrend` | Both extremes rose and the close is above EMA9 and VWAP |
| `downtrend` | Both extremes fell and the close is below EMA9 and VWAP |
| `range` | The recent window fits inside the previous one |
| `mixed` | Everything else |

These labels describe the market. They have not been shown to predict it. Print
a day's closing snapshot from any of the three:

```bash
backend/venv/bin/python backend/agent_structure.py --date 2024-01-03
```

## Trade one full day

The [day runner](../backend/agent_day.py) connects the MNQ snapshots, a provider,
the [decision format](../backend/agent_decision.py) and the paper risk checks.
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
- The [news schedule](../backend/agent_events.py) lists Fed decisions, CPI and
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
`backend/practice_runs/`. [Tests](../backend/test_agent_day.py) cover fills, costs,
blocked trades, safe stops and changes to future prices.

## Before any live model run

The commands above are offline. Everything below that calls Claude or Codex uses
a real subscription. These rules apply to every live run, including future
adapters:

- Spend nothing by default. Paid access needs explicit authorization first.
- Set a request cap before an automated run.
- Stop when billing is uncertain or the allowance runs out.
- Never fall back to paid access.

The tools enforce only part of this:

| | Enforced by the code | Left to you |
| --- | --- | --- |
| **Spending** | API keys in your environment are not passed on. Claude runs only on a Claude Pro login, and Codex only on a ChatGPT login. | Turn off paid extra usage in your account before each run. The code cannot see billing. `--confirm-credits-off` only takes your word for it. The Codex check does not ask. |
| **Requests** | Each connection check sends one question. The multi-day runner sends at most 25 a day. | Choose `--days`. It limits one run to 25 questions for each day. Restarting an unfinished day uses new questions. |
| **Stopping** | A recognized usage limit stops the run. So do two failed days in a row. Nothing retries a question or switches provider. | Stop the run yourself if you are unsure about billing. Cost is never reported. |

## Compare many days with Claude

The [multi-day runner](../backend/agent_days.py) sends the same views to Claude
through a Claude Pro login, then scores a trend rule, buy-and-hold and
sell-and-hold on the same days with the same costs. The rules use no stops.
Results are also split into days that closed above or below their open.
[Turn off paid extra usage](#before-any-live-model-run) first.

```bash
caffeinate -i backend/venv/bin/python backend/agent_days.py --days 5 --confirm-credits-off
backend/venv/bin/python backend/agent_days.py --report
```

- Claude is asked every 15 minutes, at most 25 times a day. It answers each
  question without memory of the previous ones.
- Days are full sessions from June to December 2025 in a fixed random order.
  The selector excludes 2026. This alone cannot establish that a model has never seen a session.
- Add `--only down` or `--only up` to even out a lopsided sample. The model is
  never told which kind of day it is trading. This filter uses the eventual
  close. Use it for retrospective sampling only and report each group separately.
- A usage limit stops the run. Two other failed days in a row also stop it.
  The same command continues later and restarts any unfinished day.
- Model, prompt, costs and rules are saved with the results. Changing one
  requires a new `--name`, so different setups are never mixed. Folders are
  named after the model and prompt version by default.

Add `--context` to also send the [bigger picture](../backend/agent_context.py):
the previous day's high, low and close, the overnight range, up to 15 daily
candles and 30-minute candles since 18:00. Context version `day-v4` checks
minute coverage against the Globex equity schedule, including short days.
Missing or duplicate minutes invalidate the affected periods. Daily ages
count scheduled sessions, so a gap cannot turn an older close into yesterday’s
close. A partial overnight history hides the overnight levels and the
developing daily candle. The context view has its own prompt version and
folder, so the same days can be compared with and without it. The stored price
series jumps at each quarterly contract change, so older candles are dropped
and the first days after a change have little daily history.

Claude may have seen news about these sessions in training. Withholding the
date reduces that risk without removing it. [Tests](../backend/test_agent_days.py)
run offline.

## Check whether the model remembers the day

Withholding the date is not enough if the prices give it away. The
[memory check](../backend/agent_memory.py) shows Claude the trader's 10:00 view of
past days and asks one question: what date is this? It places no trades.
[Turn off paid extra usage](#before-any-live-model-run) first.

```bash
backend/venv/bin/python backend/agent_memory.py --model claude-opus-5-5 --days 20 --confirm-credits-off
backend/venv/bin/python backend/agent_memory.py --model claude-opus-5-5 --report
```

Each day is asked about twice, in separate questions:

| View | What Claude sees |
| --- | --- |
| Original | What the trader sees with `--context`, limited to the last five trading days |
| Disguised | The same chart with prices and volume each multiplied by a random constant, and no market name or news schedule |

The report counts exact dates and guesses within three days. `luck` is how many of
those the same guesses would score against the other days in the sample. Originals
well above `luck` mean Claude recognizes the days. If disguised days fall back to
about `luck`, the disguise hides the date.

The disguise keeps the shape of the chart, so a very unusual day could still be
recognized. A low score shows that Claude could not name the date, not that
memory had no influence. [Tests](../backend/test_agent_memory.py) run offline and
check that disguised indicators match ones computed from scaled prices.
[Results from the first run](AI_TRADER_RESULTS.md#memory-check).

## Model connections

[Claude](../backend/claude_provider.py) and [Codex](../backend/codex_provider.py)
connect through their command-line tools and a subscription login. Each has a
one-question connection check that uses some of your allowance. The
[spending rules](#before-any-live-model-run) apply:

```bash
backend/venv/bin/python backend/claude_provider.py --confirm-credits-off --model sonnet
backend/venv/bin/python backend/codex_provider.py --allow-probe
```

Every model uses the same [interface](../backend/agent_provider.py). Replies are
untrusted and cannot place trades directly. New adapters should keep
authentication inside the adapter, store no secrets in Git or logs, and pass the
same tests. Only the pre-decision view may reach a model, never the outcome log.

## Tests

No model, network or market data needed:

```bash
(cd backend && ./venv/bin/python -m unittest test_agent_*.py test_claude_provider.py test_codex_provider.py)
```

A [scripted mock](../backend/mock_agent_provider.py) replays malformed replies,
timeouts and rate limits.
