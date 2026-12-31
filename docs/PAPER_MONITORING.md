# Monitoring the paper worker

The optional [Compose overlay](../compose.monitoring.yaml) adds Prometheus
to the root stack. Without it the worker opens no metrics port. The worker's
[exec health check](WORKER_RECOVERY.md#worker-health) remains independent.

## Start locally

Use a trusted local demo with synthetic data. Verify the Compose project,
database and volume first. Starting a worker can resume runnable sessions.
Adding this overlay to an existing project can recreate the worker.

```bash
docker compose -f compose.yaml -f compose.monitoring.yaml up -d --build paper_runner prometheus
```

Open [Targets](http://127.0.0.1:9090/targets) and look for one healthy
target per paper worker. Docker DNS supplies the container addresses.
Prometheus scrapes each worker every five seconds on port 9808. Only the
Prometheus UI and query API are published by the overlay, on localhost.
Keep this unauthenticated service private. Local retention settings are
six hours and 128 MB of blocks. Allow additional space for the write-ahead log.

## Diagnose an alert

[Alerts](http://127.0.0.1:9090/alerts) shows pending and firing rules. There
is no external notification or automatic restart. Check the worker log with
`docker compose logs --tail 100 paper_runner` from the same project.

| Alert | What triggered it | First check |
| --- | --- | --- |
| PaperWorkerUnreachable | Failed scrape or no targets for 15 seconds | Inspect Targets for DNS or connection errors and check container status. A suspended process cannot serve its own metrics. |
| PaperSchedulerStalled | Loop age at least 30 seconds for 10 seconds | Check database waits and pass duration. A slow pass and a blocked pass can both trigger this rule. |
| PaperSessionRetrying | The same worker saw exceptions advancing the same session on consecutive passes spanning at least 30 seconds | Inspect the exception and lease history. Check whether other sessions continue to advance before intervening. |

The scheduler rule uses a fixed 30 seconds. Review it if you tune the
Compose probe. The container health status also has its own retry delay.

With multiple workers, Docker DNS can drop a stopped replica while others
remain healthy. In that case `PaperWorkerUnreachable` can stay silent.
Compare the number of healthy targets with the expected replica count
when investigating reduced capacity.

## Queries

Use the [query page](http://127.0.0.1:9090/query) to compare workers by instance.

```promql
up{job="paper_runner"}
trading_lab_paper_loop_age_seconds
trading_lab_paper_owned_sessions
trading_lab_paper_oldest_retry_seconds
sum by (instance, outcome) (increase(trading_lab_paper_advance_attempts_total[5m]))
histogram_quantile(0.99, rate(trading_lab_paper_pass_duration_seconds_bucket[5m]))
```

An idle scheduler keeps completing passes. A healthy scrape alone says
nothing about session progress. Advance outcomes distinguish normal steps,
approval waits, completion, guardrails, failures and thrown exceptions.
Retry age measures the time between the first and latest exceptions for the
same session on consecutive passes. A single exception counts as zero seconds,
even if another session takes a long time to finish. The retry clock resets on
a pass without that exception, ownership transfer or restart. This signal
cannot detect every silent stall or retries alternating across workers.
Session IDs, lease tokens and error text stay out of exported labels.

## Verification

[Python tests](../backend/test_paper_runner_metrics.py) cover mixed healthy
and failing sessions, idle passes, pauses, approval waits and long polls.
[Rule tests](../monitoring/paper-runner.test.yml) exercise firing and recovery
with synthetic time series. CI validates both the rules and the scrape
configuration using the pinned Prometheus image.
