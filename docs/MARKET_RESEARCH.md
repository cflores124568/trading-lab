# MNQ market context research

The research question is whether information available at a decision time
helps explain subsequent price behavior. The current offline replay produces
descriptive labels. It has yet to establish predictive value or profitability.

## What replay can observe today

The cash-session loader validates consecutive MNQ minutes against the New
York cash calendar. At 09:37 Eastern, the latest five-minute bar ends at
09:35 and the first fifteen-minute bar is still unavailable. A gap stops
the session. It cannot be repaired by borrowing a later price.

For each timeframe, the classifier compares two adjacent windows of highs
and lows. It checks directional movement against EMA and VWAP, and retains
the bounds and reason behind each label. The [AI trader guide](AI_TRADER.md#what-the-model-sees)
lists each label and its rule.

The [optional context](../backend/agent_context.py) adds overnight extremes,
previous-session levels, daily history including today so far, and 30-minute
bars. [Scheduled events](../backend/agent_events.py) cover a limited date range.
Before comparing replay and backtest entries, check that the database holds
[verified bar times](SESSION_STRATEGIES.md#checking-an-older-database).

## Proposed experiments

- Compare daily context with 30-minute price action across extended hours.
  Keep developing candles separate from completed bars and publish the
  running high and low only as observed at each replay step.
- Measure reactions near historical wicks, candle opens, EMA8, EMA21 and
  VWAP. Freeze each reference when it becomes observable. For example,
  a daily open can be observed immediately, but its final volume can only
  qualify it as a high-volume session after the close.
- Compare full candle range with prior ATR and historical ranges for the
  same time of day. Match developing candles by elapsed time. Separate
  scheduled events known in advance from surprise moves observed later.
- Evaluate whether a reference is reached before invalidation or session
  end. Flag minutes where OHLC data cannot establish which happened first.

## Validation

Change future prices and verify that earlier snapshots remain identical.
Use earlier sessions to select parameters and later sessions for evaluation.
Report sample sizes, incomplete sessions, time to target and adverse movement.
For simulated trades, include costs and slippage and keep risk controls
consistent across comparisons. Report ambiguous outcomes separately.
