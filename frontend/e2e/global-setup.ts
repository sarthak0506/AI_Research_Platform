import { mkdirSync, writeFileSync } from "node:fs";

import { request, type FullConfig } from "@playwright/test";

import { STATE_DIR, TOPIC, uniqueEmail, waitForRun } from "./helpers";

/** One user with one finished Quick run, shared by the read-only specs (report, a11y, buttons). */
export default async function globalSetup(config: FullConfig): Promise<void> {
    const baseURL = config.projects[0]?.use.baseURL;
    const api = await request.newContext({ baseURL });
    const email = uniqueEmail("seed");
    const password = `e2e-${crypto.randomUUID()}`; // pragma: allowlist secret (random, test-only)
    const register = await api.post("/api/v1/auth/register", {
        data: { email, password, display_name: "E2E Seed" },
    });
    if (!register.ok()) throw new Error(`register: ${register.status()} ${await register.text()}`);
    const login = await api.post("/api/v1/auth/login", { data: { email, password } });
    if (!login.ok()) throw new Error(`login: ${login.status()}`);
    const { access_token: token } = (await login.json()) as { access_token: string };
    const start = await api.post("/api/v1/research", {
        data: { topic: TOPIC, mode: "quick" },
        headers: { Authorization: `Bearer ${token}`, "Idempotency-Key": crypto.randomUUID() },
    });
    if (!start.ok()) throw new Error(`start: ${start.status()} ${await start.text()}`);
    const { run_id: runId } = (await start.json()) as { run_id: string };
    const run = await waitForRun(api, token, runId);
    // The other specs read this report: it must have been published, not withheld or failed.
    if (!run.report_id || !run.status.startsWith("completed"))
        throw new Error(`seed run ended ${run.status} (report ${run.report_id ?? "none"})`);
    mkdirSync(STATE_DIR, { recursive: true });
    writeFileSync(
        `${STATE_DIR}seed.json`,
        JSON.stringify({ email, password, runId, reportId: run.report_id }),
    );
    await api.dispose();
}
