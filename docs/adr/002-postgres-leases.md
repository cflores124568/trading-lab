# 002. Give paper workers Postgres leases

**In use since Phase 3E.**

The API already stores which sessions should run in Postgres. A worker
can query those rows directly. A job broker would deliver work, but it
could not decide whether a worker is still allowed to commit the next bar.

Suppose a worker stalls after calculating a fill. Its lease expires.
Another worker takes over. The first worker wakes up with a plausible
fill and no right to save it.

The [lease repository](../../backend/services/paper_runner_lease_repo.py)
issues a new token on takeover. The [commit check](../../backend/services/paper_session_repo.py)
checks the owner, token and expiry against the database clock. It also
checks the session version. If ownership changed, Postgres rolls back
the bar and its events together.

A replacement worker may have to wait for the lease to expire. In return,
the recovery rule stays simple. A worker can resume from the last committed state
without trusting the old process to shut down cleanly.

The [fencing tests](../../backend/test_paper_runner_fencing.py) force
takeover during a bar and check that the old worker leaves no fill behind.
