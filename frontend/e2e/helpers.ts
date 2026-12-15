import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const STATE_DIR = fileURLToPath(new URL("./.state/", import.meta.url));
export const TOPIC = "Community gardens in the town of Larkfield";
const TERMINAL = new Set([
    "completed",
    "completed_with_warnings",
    "failed",
    "cancelled",
    "blocked",
]);

export interface Seed {
    email: string;
    password: string;
    runId: string;
    reportId: string;
}

export function seed(): Seed {
    return JSON.parse(readFileSync(`${STATE_DIR}seed.json`, "utf8")) as Seed;
}

export function uniqueEmail(prefix: string): string {
    return `${prefix}-${Date.now()}-${Math.floor(Math.random() * 1e6)}@e2e.example`;
}

/** Waits for a run to finish via the API (the UI is checked separately). */
export async function waitForRun(
    request: APIRequestContext,
    token: string,
    runId: string,
): Promise<{ status: string; report_id: string | null }> {
    const deadline = Date.now() + 200_000;
    for (;;) {
        const res = await request.get(`/api/v1/research/${runId}`, {
            headers: { Authorization: `Bearer ${token}` },
        });
        expect(res.ok()).toBeTruthy();
        const run = (await res.json()) as { status: string; report_id: string | null };
        if (TERMINAL.has(run.status)) return run;
        if (Date.now() > deadline) throw new Error(`run ${runId} still ${run.status}`);
        await new Promise((r) => setTimeout(r, 2000));
    }
}

export async function setTheme(page: Page, theme: "light" | "dark"): Promise<void> {
    await page.addInitScript((t) => localStorage.setItem("theme", t), theme);
}

/**
 * Signs the page's browser context in as the seeded user (sets the refresh cookie). Each test signs
 * in for itself: refresh tokens rotate on use and a replayed one revokes the session, so a saved
 * cookie cannot be shared between tests.
 */
export async function signIn(page: Page): Promise<void> {
    const { email, password } = seed();
    const res = await page.request.post("/api/v1/auth/login", { data: { email, password } });
    expect(res.ok(), `login ${res.status()}`).toBeTruthy();
}
