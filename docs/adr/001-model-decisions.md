# 001. Route model proposals through paper approval

**Proposed.** The runner uses a deterministic policy today. It has no model client.

A model can take seconds to answer. The [runner](../../backend/services/paper_runner_service.py)
holds a session lock and a database transaction while it advances a bar.
Waiting there would tie up both while the session might need a pause.

Save the observation and a request ID, pause advancement and commit.
Call the model outside the transaction. When the reply arrives, verify that
the request still belongs to the current session and bar. Discard stale
replies. Validate the proposed actions before asking anyone to approve them.

Use the paper runner's `pending_decision` only once a valid proposal exists.
Keep the outstanding model request separate. An operator must be able to
see exactly what they are approving. The model cannot resolve the decision.

This reuses the part that already handles a lost response. If the server
commits an approval but the client times out, the retry finds the receipt.
It leaves any newer proposal alone.

The [approval tests](../../backend/test_paper_approval_resolution.py)
cover receipt recovery and conflicting approvals. A model adapter will
also need tests for late replies and duplicate requests.
