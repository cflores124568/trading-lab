# Paper worker recovery

Paper sessions advance in a separate worker process, not in the API. If a
worker dies mid-session, another one picks up at the saved bar. This page
explains how that happens without processing a bar twice. The reasoning is in
the [decision record](adr/002-postgres-leases.md).

## Leases

Starting a session saves the intent to run. A worker must then claim an
expiring PostgreSQL lease before advancing it.

- Only one worker can hold a session's lease.
- Heartbeats extend the lease. When they stop, it expires.
- A new worker taking over receives a new token, so the old one is locked out.
- Pausing a session or engaging the kill switch revokes the lease.
- One worker can take turns across several sessions, and running several
  workers is safe.

```bash
cd backend
./venv/bin/uvicorn main:app --reload
./venv/bin/python paper_runner_worker.py
```

Docker Compose runs the same worker as `paper_runner`.

## Worker health

Both Compose configurations run `python paper_runner_worker.py --healthcheck`.
The command exits successfully when Postgres answers `SELECT 1` and the
scheduler has recently completed a pass. An idle pass counts. A single
session can still fail repeatedly while the loop keeps running.

Each worker publishes a monotonic timestamp by replacing a file on its own
in-memory mount. The probe reads it from a separate process. If the scheduler
freezes, the timestamp stops changing even when Postgres still answers.
This signal has no effect on lease ownership, session state or restarts.

| Probe output | What to check |
| --- | --- |
| `scheduler loop stale` | Inspect worker logs for slow passes, blocked queries or snapshot write failures. |
| `loop snapshot missing or invalid` | Wait for the first pass, then check the worker's private mount and permissions. |
| `database check failed` | Check database readiness and connectivity from the worker. |

`PAPER_RUNNER_STALE_SECONDS` defaults to 30. A pass that takes that long
can trigger a stale result. Tune against measured pass times under load.
Compose waits for five consecutive failures before marking the container
unhealthy. The root file checks every 30 seconds and the backend file every
10 seconds. The stale threshold alone does not predict detection time.

Outside Compose, the command checks only the database unless both processes
use the same `PAPER_RUNNER_HEALTH_DIR`. Give each worker a fresh, private,
writable directory on the same machine as its probe.

For scrape health, scheduler timing and repeated session errors, see
[paper worker monitoring](PAPER_MONITORING.md).

## One transaction per bar

Execution state, the cursor, events and candidate updates for a bar commit
together. Before commit, the worker locks the session and lease rows and checks
the session version, owner, token and expiry. Expiry uses `clock_timestamp()`,
so a lease that ran out during processing cannot pass on the transaction's
start time.

If the worker lost ownership or the session changed, the whole bar rolls back.
In-memory copies update only after commit and reject late, older versions.
Recording a failure goes through the same checks, so a failing worker cannot
overwrite a newer pause, kill switch or owner.

An API request working from an old snapshot gets HTTP 409. Refresh and retry.
Deploy the API and worker together so every writer maintains the version
counter.

## Controls

Start, pause, status changes and the kill switch each save session status,
runner intent, lease changes and audit records in one transaction. If any write
fails, the previous state and lease remain.

- Setting status to `running` applies the same guards as starting the runner,
  including the kill switch, pending approvals and qualification limits.
- Resuming keeps the saved window, polling interval and cursor.
- Pause and stop keep positions, resting orders and progress.
- A stopped session must return to `ready` before it can start.
- Resetting the kill switch does not resume work.

Before claiming a lease, a worker rechecks that the session is still runnable.
It also rebuilds its signal history if another process moved the cursor.

## Tests

The PostgreSQL tests are opt-in, create their own schema and never use
`DATABASE_URL`. They cover pause and kill races, version conflicts, expiry
during processing, takeover, rollback after a fill and control failures.

```bash
cd backend
DATABASE_URL= ./venv/bin/python -m unittest test_db_transactions test_paper_runner_fencing test_paper_runner_worker test_paper_runner_health test_paper_session_repo
PAPER_FENCING_TEST_DSN='<isolated PostgreSQL DSN>' ./venv/bin/python -m unittest test_paper_controls test_paper_runner_fencing test_paper_approval_resolution
```

CI runs them against a real PostgreSQL service. To run the freeze drill on
POSIX, supply a disposable test database. Like the fencing cases, the drill
leaves its schema in that database. The test starts its own idle worker
in a unique schema and uses a five-second threshold. It suspends the worker,
checks that only the database-only probe passes, then resumes the worker
and waits for a new pass.

```bash
DATABASE_URL= PAPER_FENCING_TEST_DSN='<isolated PostgreSQL DSN>' ./venv/bin/python -m unittest -v test_paper_runner_health.ProcessProbeTests
```
