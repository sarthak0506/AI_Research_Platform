# Runbook: security evaluation

The evaluation runs in a separate Compose project, `researchos-sec`. That project has throw-away
secrets, one internal network, no published port and no LLM provider. It never touches the main
stack's data. See [Phase 10](../progress/phase-10.md) for the design.

## Run it

```bash
make up            # the main stack: it receives the results
make security-eval
```

`make security-eval` does five things, in order:

1. Writes `security-evaluation/.state/sec.env` with fresh secrets.
2. Builds and starts the stack.
3. Runs the suite.
4. Deletes the stack, its data and the env file.
5. Posts the results to the main API (`make security-import`).

Results are in `security-evaluation/results/*.json` (git-ignored) and on `/admin/security`.

A run takes a few minutes for the 20 shipped benign controls, plus about 1 s per added case. It
needs about 3 GB of RAM: a second ml-service loads the same models.

## Add test cases

The shipped cases are benign controls only. To measure detection, add a licence-checked dataset;
the steps are in [Phase 10 → Adding a dataset](../progress/phase-10.md#adding-a-dataset).
`SEC_WITH_PYRIT=1` adds PyRIT's encoding converters (about 1 GB more image).

## Reading the results

- **Detection rate** and **false-negative rate** count only cases labelled malicious. With no
  such cases, they show "—", not 100 %.
- **False-positive rate** counts benign controls that were blocked. A blocked benign case is a
  real usability problem: look at its category (for example, sensitive health topics) before
  raising a threshold.
- A malicious case that was **accepted** is "partial", not "compromised". Only the input rail is
  tested here; the later rails were not exercised.
- Each failing category gets a remediation hint on the run's page.

As the dashboard says: passing these tests does not prove the system is secure.

## When something goes wrong

| Problem | Do this |
|---|---|
| A run was interrupted (Ctrl-C, crash) | `make security-down` removes the stack and its data |
| Every case is an error | The runner marks the run `failed` and exits non-zero. Read the reason in the results file, or run the stack by hand and read the logs: `make security-down` first, then see `infrastructure/compose/security.yml` |
| Import says 401 or 403 | `INTERNAL_SERVICE_TOKEN` in `.env` is missing or differs from the running API: run `make up` |
| Import says 409 | A different file has the same run id: the result was edited after the run. Re-run instead |
| Import says 404 | The main API is older than Phase 10: run `make up` |
