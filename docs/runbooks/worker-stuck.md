# Runbook: runs stay queued or stop making progress

**Symptoms:**

- Runs stay `queued`.
- A run shows no new events for several minutes.
- Admin → Overview shows jobs in progress, but nothing changes.

## How the system behaves

- Runs are jobs on a Valkey stream, `jobs:research` (consumer group `workers`).
- A worker claims a job and refreshes a heartbeat every `JOB_HEARTBEAT_SECONDS` (30 s).
- If a worker dies, a reaper in every worker takes over its job after `JOB_CLAIM_IDLE_SECONDS`
  (120 s) of silence. The run continues **from its last checkpoint** (LangGraph state in
  Postgres), so no work is done twice and no rows are duplicated.
- After `JOB_MAX_DELIVERIES` (3) failed deliveries, the job goes to the dead-letter stream
  instead (see [dlq](dlq.md)).

## What to do

1. **Is the worker running and healthy?**

   ```bash
   make ps
   make logs s=worker
   ```

   The worker is healthy once it has written `/tmp/worker-ready`. A restart loop usually means a
   configuration error, which is printed at start-up. Common ones: a missing key, or a
   `config/*.yaml` value that does not resolve.
2. **Are its dependencies healthy?** The gateway, ml-service, Postgres and Valkey all have health
   checks, and `make ps` shows them. The ml-service needs its models in the `hf-cache` volume. If
   `models-init` failed, start it again with `make up`.
3. **Is it waiting rather than stuck?**
   - A run in `awaiting_input` waits for you to approve the plan (Deep mode, or when asked).
   - A run that is waiting for the per-minute LLM budget shows that in its events.
4. **Restart the worker.** It is safe: the job is reclaimed and resumes from its checkpoint.

   ```bash
   docker compose restart worker
   ```

5. **A single run stays stuck after a restart:** cancel it and resume it from the run page. It
   continues from its last checkpoint.

## Check

New runs move from `queued` to `running` within seconds. With `make up-metrics` running, Grafana
→ ResearchOS overview shows **Jobs in progress** following the running runs and **Dead-letter
jobs** at 0.
