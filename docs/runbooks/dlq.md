# Runbook: dead-letter queue not empty

**Symptoms:**

- Prometheus alert `DeadLetterQueueNotEmpty` (with `make up-metrics`).
- Grafana's dead-letter panel is above 0.
- A run stays `failed` with a "max deliveries reached" error.

## What it means

A job was delivered `JOB_MAX_DELIVERIES` times (3) and never acknowledged. Usually the worker
crashed or was killed while running it each time. The reaper then moved it from `jobs:research`
to `jobs:research:dlq`, so it is not retried forever. The run itself is marked failed. Its
checkpoint is still in Postgres.

## What to do

1. **List the dead letters.** They hold the run id and the reason, never user content.

   ```bash
   docker compose exec valkey sh -c 'REDISCLI_AUTH="$VALKEY_PASSWORD" valkey-cli XRANGE jobs:research:dlq - +'
   ```

2. **Find out why the run kept failing.** Read the worker log around the times of the deliveries:

   ```bash
   make logs s=worker
   ```

   Also look at Admin → Errors and the run's page. Fix the cause first, for example memory
   (the worker was killed by the OOM killer), a bad configuration value, or a bug. Otherwise the
   run fails the same way again.
3. **Resume the run** from its page (**Resume**), or with `POST /api/v1/research/{id}/resume`. It
   is queued again and continues from its checkpoint.
4. **Remove the dead letter** once the run is resumed or deliberately abandoned. Use the entry id
   from step 1:

   ```bash
   docker compose exec valkey sh -c 'REDISCLI_AUTH="$VALKEY_PASSWORD" valkey-cli XDEL jobs:research:dlq <entry-id>'
   ```

   The alert clears when the stream is empty.

Nothing removes dead letters automatically, on purpose: each one is a run that failed three times
and deserves a look.
