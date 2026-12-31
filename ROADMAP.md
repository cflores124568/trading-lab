# Roadmap

| Feature | Status |
| --- | --- |
| [Backtesting](docs/CPP_KERNEL.md) | Shipped |
| Market replay | Shipped |
| [Prop firm evaluation](docs/PROP_FIRM_RULES.md) | Shipped |
| [Paper trading](docs/PAPER_TRADING_GUIDE.md) | Shipped |
| [Alpha Lab strategy research](docs/ALPHA_LAB.md) | Shipped |
| [MCP server](docs/MCP.md) | Shipped |
| Market session reliability | In progress |
| [AI trader](docs/AI_TRADER.md) | In progress |
| [Published research results](docs/AI_TRADER_RESULTS.md) | In progress |
| [Cloud operations and worker reliability](docs/WORKER_RECOVERY.md#worker-health) | In progress |
| Live market data for paper trading | Planned |

## In progress: market session reliability

The app should always know when the market is open, and every tool should read
the same candle the same way.

- [Stored bar times](docs/SESSION_STRATEGIES.md#stored-bar-times) now agree
  between backtests and AI replay, in winter and summer.
- Check older databases, repair any shifted data and repeat the runs that used it.
- [Daily and weekly candles](docs/SESSION_STRATEGIES.md#stored-bar-times) now follow
  the 18:00 New York trading day, and date ranges never cut a candle short.
- [Opening range and VWAP entries](docs/SESSION_STRATEGIES.md#session-contract) now
  skip stock market holidays and stop at early closes.
- Support sessions that run overnight.
- Tell a scheduled market break apart from missing data.

## In progress: AI trader

Claude can already trade full past sessions and be compared with simple rules on
the same days. Still to do:

- Ask for a decision when a setup appears, not only on a timer.
- Recover in the middle of a session without repeating a trade.
- Compare models on sessions none of them have seen.

## In progress: cloud operations and worker reliability

Can we tell when a paper worker has stopped making progress, and how long
does another worker take to resume the session?

- The [paper worker check](docs/WORKER_RECOVERY.md#worker-health) detects
  a frozen scheduler even when PostgreSQL responds.
- [Prometheus](docs/PAPER_MONITORING.md) tracks scheduler passes, advance
  outcomes and repeated session errors. Alerts distinguish an unreachable
  worker from a stalled scheduler and repeated retries.
- Next, chart a simulated session in Grafana and check for missed progress
  across worker changes.
- Run two workers on a local Kubernetes cluster. Measure time to the next
  committed bar after a failure and compare the events with an uninterrupted
  run. Test [stale worker protection](docs/WORKER_RECOVERY.md) separately.
- Exercise deployment checks in CI and document how to reproduce the drill.

## Other planned work

- **Research results:** publish the strategy findings, including the ideas that failed,
  once session timing is fixed. Include the steps to reproduce them.
- **Live market data:** connect a Databento feed to the existing
  [event rules](docs/PAPER_RUNNER.md#market-events).
- **Reliability:** extend the recovery drills to duplicate events and
  database failures.
- **Hosting:** add authentication, HTTPS and monitoring before the full app goes
  public. Only the replay demo is public today.

Trading stays simulated throughout. Broker connections are not planned.
