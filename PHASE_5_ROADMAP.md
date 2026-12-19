# Phase 5 · Agent practice and evaluation

[Project overview](README.md) · [Alpha Lab roadmap](PHASE_4_ROADMAP.md) · [Run the prototype](PHASE_5A.md)

Phase 4 evaluates strategies. Phase 5 asks a different question. Given only the information available at a decision point, how consistently does a person or policy follow a trading plan?

Only the offline slice of 5A is implemented. The remaining milestones are proposals. Each row describes evidence needed to demonstrate the feature.

| Phase | Scope | Demonstration |
| --- | --- | --- |
| [5A](PHASE_5A.md) | Blind replay environment · prototype | Run a synthetic episode today. Next, replay historical bars through the same observation boundary and verify that changing future bars leaves earlier inputs unchanged. |
| 5B | Model decisions and simulated execution | Validate structured responses, record model and prompt versions, handle timeouts, and test rejected proposals against existing paper risk rules. |
| 5C | Human and agent comparison | Collect decisions independently on the same unseen session and reveal differences after both finish. |
| 5D | Benchmark suite | Compare policies against fixed baselines on held-out sessions, reporting drawdown, violations, costs and variation across runs. |
| 5E | Coaching and memory | Link feedback to specific decisions and verify that held-out results cannot leak into later benchmark prompts. |
| 5F | Multiple agents | Measure whether an additional reviewer improves decisions enough to justify the latency and cost. |
| 5G | Failure drills | Inject stale data, missing bars and model outages. Verify safe stops and reproducible recovery. |
| 5H | Extended paper evaluation | Review repeated shadow sessions under predefined criteria with explicit operator approval for each handoff. |

All phases stay within simulation and paper research. Keep model outputs untrusted, risk limits under deterministic control and operator approvals explicit. Phase 5 grants no additional MCP permissions and introduces no brokerage connectivity.
