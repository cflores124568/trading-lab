# Phase 5 · Agent practice and evaluation

[Project overview](README.md) · [Alpha Lab roadmap](PHASE_4_ROADMAP.md) · [Run the prototype](PHASE_5A.md)

Phase 4 evaluates strategies. Phase 5 asks a different question. Given only the information available at a decision point, how consistently does a person or policy follow a trading plan?

5A and 5B.1–5B.2 work offline. The remaining milestones are proposals. Each row describes evidence needed to demonstrate the feature.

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
| 5B.3 | Claude subscription adapter | Verify supported authentication, account limits and disabled overages before a single opt-in probe. Block the probe if zero additional spend cannot be established. |
| 5B.4 | Market context and setup detection | Compute features from completed bars only. Record why the detector requested or skipped a decision. Test against future-price changes. |
| 5B.5 | Decision validation | Parse a common versioned schema for action, applicable stop and target, confidence and reason. Reject malformed or incompatible proposals before simulation. |
| 5B.6 | Deterministic risk | Apply existing paper risk limits and sizing outside the model. Test rejected proposals and next-open fills. |
| 5B.7 | Usage and budgets | Require request caps and a zero-dollar default before automated runs. Stop on uncertain billing or exhausted allowances. Never fall back to paid access. |
| 5B.8 | Checkpoints and recovery | Persist replay position, pending decision and usage. Resume after confirmed reset without duplicating decisions or fills. Handle weekly limits and unknown reset times. |
| 5B.9 | Decision logs and evaluation | Record input, model and prompt versions, validation and risk outcomes, latency, tokens and cost when available. Exclude secrets. |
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
(cd backend && ./venv/bin/python -m unittest test_agent_provider test_agent_gym test_agent_history test_agent_practice)
```
