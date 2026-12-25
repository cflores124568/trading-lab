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
| Published research results | Planned |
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

- Run the [memory check](docs/AI_TRADER.md#check-whether-the-model-remembers-the-day) to
  see if the model recognizes past days, and if disguising them stops it.
- Ask for a decision when a setup appears, not only on a timer.
- Recover in the middle of a session without repeating a trade.
- Compare models on sessions none of them have seen.

## Planned

- **Research results:** publish findings, including the ideas that failed, once
  session timing is fixed. Include the steps to reproduce them.
- **Live market data:** connect a Databento feed to the existing
  [event rules](docs/PAPER_RUNNER.md#market-events).
- **Reliability:** longer tests of worker restarts, duplicate events and
  database failures.
- **Hosting:** add authentication, HTTPS and monitoring before the full app goes
  public. Only the replay demo is public today.

Trading stays simulated throughout. Broker connections are not planned.
