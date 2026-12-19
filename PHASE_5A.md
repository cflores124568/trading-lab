# Phase 5A · Offline agent replay

[Phase 5 roadmap](PHASE_5_ROADMAP.md) · [Implementation](backend/agent_gym.py) · [Tests](backend/test_agent_gym.py)

**Status — working CLI prototype.** Eight synthetic open/close pairs produce seven decisions. The reference policy follows momentum using fixed rules. This example runs without a model, credentials, market data downloads or a database.

## Try it

From the repository root with Python 3.10+, play first if you want to avoid seeing the answers.

```bash
python3 backend/agent_gym.py --play
python3 backend/agent_gym.py
python3 backend/agent_gym.py --jsonl
(cd backend && python3 -m unittest -v test_agent_gym)
```

When flat, choose `buy`, `sell` or `hold`. When holding one unit, choose `hold` or `exit`. The same fixture repeats on every run. Use it to inspect mechanics, since repeated practice on a known path cannot measure generalization.

## Read a decision

```text
Bar  Close  Action  Next open  Position  Reward  Total
  1    101  hold          101        +0      +0     +0
  2    103  buy           105        +1      +1     +1
  3    106  hold          106        +1      -2     -1
  4    104  exit          103        +0      -1     -2
```

At bar 2 the policy sees a close of 103. It enters at the next open of 105 and earns one point by the close of 106. At bar 4 it requests an exit at a close of 104. The position remains exposed until the next open of 103, costing one more point. The full run ends at **−3 gross points**.

## Observation and execution contract

1. The callback receives immutable completed bars, the current signed position and cumulative points through the latest close. The replay function withholds the following bar. In-process Python callbacks must be trusted because they can access module globals.
2. The simulator rejects unsupported actions, adding to an existing position and direct reversals. An exit must precede a change of direction.
3. The prior position earns the gap to the next open. The resulting position earns the move from that open to the next close. Open exposure is marked at the final close.
4. Each JSON line pairs the pre-decision observation with the chosen action and subsequent outcome. Only the observation belongs in a decision prompt.

This isolated exercise omits fees, spread, slippage, contract multipliers and the production paper risk gate. It never creates a paper session. Historical input and model integration remain on the [roadmap](PHASE_5_ROADMAP.md).
