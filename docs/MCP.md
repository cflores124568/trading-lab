# Trading Lab MCP

The local MCP server lets agents inspect candidates and paper sessions.
Agents can also add an audited note. The server uses the same read services
as FastAPI and loads `backend/.env`.

## Codex connection

Create a local `.codex/config.toml` in a trusted checkout. Replace
`/path/to/trading-lab` with the absolute path to your checkout.
Git ignores this local configuration.

```toml
[mcp_servers.trading_lab]
enabled = true
required = false
command = "/path/to/trading-lab/backend/venv/bin/python"
args = ["/path/to/trading-lab/backend/mcp_server.py"]
cwd = "/path/to/trading-lab/backend"
startup_timeout_sec = 15.0
tool_timeout_sec = 30.0
enabled_tools = [
  "list_candidates",
  "get_candidate",
  "list_paper_sessions",
  "get_paper_session",
  "list_policy_decisions",
  "add_operator_note",
]
```

Set up the backend virtual environment first. Start Docker for database
access. Restart Codex and check that `trading_lab` appears under MCP servers.

## Tools

| Tool | Purpose |
| --- | --- |
| `list_candidates` | List candidates, optionally by status |
| `get_candidate` | Inspect one candidate and its paper handoff |
| `list_paper_sessions` | List paper sessions and runner health |
| `get_paper_session` | Inspect execution, policy, risk and scorecard state |
| `list_policy_decisions` | Inspect recent proposals, blocks and resolutions |
| `add_operator_note` | Add an audited note to a paper session |

## Resources

Resources provide stable JSON context without asking an agent to choose and
call a tool first:

| URI | Contents |
| --- | --- |
| `trading-lab://candidates` | Candidate index |
| `trading-lab://candidate/{candidate_id}` | One candidate and paper handoff |
| `trading-lab://paper-sessions` | Paper-session health index |
| `trading-lab://paper-session/{paper_session_id}` | One bounded runtime snapshot |
| `trading-lab://paper-session/{paper_session_id}/policy-decisions` | Latest 100 policy events |

The bounded paper-session snapshot also exposes the source-neutral market-event
cursor and last accepted market trade. These fields are read-only inspection
state; MCP has no market-event ingestion or trading mutation tool.

## Safety boundary

The sample enables five read tools and one write tool. The server exposes
no tools to start a runner, approve a decision, change risk controls,
modify a candidate or place an order.

`add_operator_note` requires a stable `idempotency_key`. The server records
`mcp-operator` as the actor on an `operator_note_added` event. A retry with
the same key and arguments returns the original event. The server rejects
a reused key if the arguments change.

The server runs over stdio, so it adds no network control surface. Any future
control tool must use the same approval and risk services as the API and prove
it cannot bypass them.

## Manual smoke test

From `backend/`:

```bash
./venv/bin/python mcp_server.py
```

The process waits for MCP messages on stdio, so no normal terminal output after
startup is expected.
