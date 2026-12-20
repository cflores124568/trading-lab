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
(cd backend && ./venv/bin/python -m unittest test_codex_provider test_claude_provider test_agent_provider test_agent_gym test_agent_history test_agent_practice)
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
