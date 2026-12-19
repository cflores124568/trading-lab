# 003. Keep risk checks outside the policy

**In use since Phase 3C.**

A policy can propose a buy when the configured order size is two
contracts and the session limit is one. The limit must hold even if
someone changes the strategy.

The [policy](../../backend/services/paper_policy_service.py) proposes actions.
In autonomous paper mode, the [runner](../../backend/services/paper_runner_service.py)
passes the proposal and session to [assess_pretrade_risk](../../backend/services/paper_risk_service.py).
A block clears the execution list, pauses the runner and records the
violations. The operator can see what the policy wanted and why the
runner refused it.

Approval mode takes a different path. The runner saves the proposal
and waits. When the operator approves, the resolver checks hard guardrails
again. It does not rerun the full autonomous assessment. Shadow mode
records the proposal without executing it.

The [risk tests](../../backend/test_paper_risk.py) exercise each pretrade
rule. The [approval tests](../../backend/test_paper_approval_resolution.py)
show that a hard guardrail can still stop an approved action.
