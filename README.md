# Trading Lab

[![CI](https://github.com/cflores124568/trading-lab/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/cflores124568/trading-lab/actions/workflows/ci.yml)

A full-stack research platform for futures trading. Backtest a strategy, replay the market candle by candle, check the result against prop firm rules and paper trade it with a person approving every order.

**[Try the replay demo in your browser](https://cflores124568.github.io/trading-lab/)**. It uses fictional prices and needs no account or setup.

![Replaying a trade in the browser demo](docs/images/replay-demo.png)

## Why I built it

I kept missing the New York session while working at TruLuxe, so I wanted a way to replay those mornings after work. I could pass a prop firm evaluation and still struggle to turn a consistent profit. Trading Lab started as a way to see which trades passed the rules and what they actually earned after costs.

## What it does

| Feature | What you can do |
| --- | --- |
| **Backtesting** | Run and sweep strategies with commission, slippage, stops and position sizing |
| **Market replay** | Step through past sessions, place trades by hand and compare them with a strategy |
| **Prop firm evaluation** | Check daily loss, drawdown, consistency and profit target rules |
| **Alpha Lab** | Search strategy settings unattended, then test the survivors on data they have not seen |
| **Paper trading** | Run a strategy in shadow, approval or autonomous mode with separate risk checks |
| **AI trader** | Let Claude trade past sessions without being sent the date or later prices, then score it against simple rules |

All trading is simulated. Nothing connects to a broker.

### Approve a trade before it happens

The runner stops on each proposed trade and waits. Risk checks run separately from the strategy, and a kill switch stops everything.

![A paper session waiting for approval](docs/images/paper-approval.png)

### Keep every failed attempt

Alpha Lab splits history into development, validation and holdout data, and records every trial it runs.

![An Alpha Lab campaign with its data split and trial ledger](docs/images/alpha-lab.png)

*Screenshots use fictional prices. The numbers are not trading results.*

## How it fits together

```mermaid
flowchart LR
    UI[SolidJS app] --> API[FastAPI]
    AI[AI agents] -->|inspect and add notes| MCP[MCP server]
    MCP --> DB
    API --> K[C++ backtest kernel]
    API --> DB[(PostgreSQL + TimescaleDB)]
    PW[Paper trading worker] --> DB
    RW[Research worker] --> K
    RW --> DB
```

| Layer | Technology |
| --- | --- |
| Frontend | SolidJS, TypeScript, Tailwind CSS, Lightweight Charts |
| Backend | Python 3.12, FastAPI, pandas, NumPy |
| Backtest kernel | C++17 with pybind11, plus a Python fallback |
| Data | PostgreSQL 16, TimescaleDB, Databento |
| Infrastructure | Docker Compose, Terraform, AWS, GitHub Actions |

## Problems worth reading about

- **A fast backtest that matches the slow one.** The C++ kernel ran 100,000 bars in about 36 ms on an M1 Air, against 3 seconds or more in Python. Parity tests require both to produce identical trades and equity. [Kernel notes](docs/CPP_KERNEL.md)
- **An approval that cannot execute twice.** If the server commits a trade but the response is lost, a retry finds the receipt instead of trading again. [Paper runner](docs/PAPER_RUNNER.md#approving-a-trade-exactly-once)
- **A worker that can die mid-session.** Another worker takes over when the lease expires, and the old one can no longer write. CI tests this against real Postgres. [Worker recovery](docs/WORKER_RECOVERY.md)
- **A search that cannot fool itself quietly.** Finalists must survive higher costs, neighboring settings and different market conditions before one look at the holdout. [Alpha Lab](docs/ALPHA_LAB.md)
- **An AI replay that does not leak later prices.** Tests change prices later in the session and check that everything sent to the model before that point stays identical. This covers the inputs, not what a model may remember from training. [AI trader](docs/AI_TRADER.md)

The [decision records](docs/adr/) explain the main tradeoffs.

## Known limitation

Databases imported with earlier versions may hold bars that are four or five hours early. The import now compares stored bars with the archive and stops if it cannot confirm their times. I am checking my own data and repeating affected runs before publishing any results that came from a database. [Details](docs/SESSION_STRATEGIES.md#checking-an-older-database)

## Quick start

To try the decision replay with only Python 3.10+:

```bash
python3 backend/agent_gym.py --play
```

For the full app you need Python 3.12+, Node.js 22 and Docker. Run each block from the repository root. Install the backend first, because the next step uses it to import data:

```bash
cd backend
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

Start the database:

```bash
npm run bootstrap
```

This creates `backend/.env` if needed, starts TimescaleDB and imports any parquet files in `backend/data/futures_1m`. It does not start the app. Run the backend and frontend in separate terminals:

```bash
cd backend
./venv/bin/uvicorn main:app --reload
```

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. API docs are at `http://localhost:8000/docs`.

Paper sessions and Alpha Lab searches stay queued until their workers run. Start the [paper worker](docs/PAPER_TRADING_GUIDE.md#quick-start) or the [research worker](docs/ALPHA_LAB.md#unattended-search) when you need them.

### Market data

The app supports NQ, MNQ, ES, MES, GC and MGC. Historical data comes from Databento and costs money. Check the price first:

```bash
cd backend
./venv/bin/python fetch_databento.py --update --check-cost
```

**The next command can charge your Databento account.** Run it only if you accept that price, then import the data:

```bash
cd backend
./venv/bin/python fetch_databento.py --update
./venv/bin/python db/migrate_parquet_to_pg.py
```

## Documentation

| Guide | Covers |
| --- | --- |
| [Paper trading guide](docs/PAPER_TRADING_GUIDE.md) | Running a paper session from start to finish |
| [Paper runner](docs/PAPER_RUNNER.md) | Execution rules, approvals, risk checks and market events |
| [Worker recovery](docs/WORKER_RECOVERY.md) | Leases, crashes and competing workers |
| [Alpha Lab](docs/ALPHA_LAB.md) | Strategy search, validation and the holdout |
| [AI trader](docs/AI_TRADER.md) | Replaying sessions with a rule, a script or Claude |
| [AI trader results](docs/AI_TRADER_RESULTS.md) | What Claude earned, and how often it recognized the dates |
| [Market research](docs/MARKET_RESEARCH.md) | Research questions and how results are validated |
| [Session strategies](docs/SESSION_STRATEGIES.md) | Opening Range Breakout and VWAP rules |
| [Prop firm rules](docs/PROP_FIRM_RULES.md) | What the evaluator checks and what it does not |
| [C++ kernel](docs/CPP_KERNEL.md) | Building the kernel and the Python fallback |
| [MCP server](docs/MCP.md) | Connecting an AI agent to inspect sessions |
| [Deployment](docs/DEPLOYMENT.md) | Terraform, AWS and rollback |
| [API spec](docs/openapi.json) | Every endpoint |

See the [roadmap](ROADMAP.md) for what is next.
