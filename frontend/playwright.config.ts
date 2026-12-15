import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against the separate e2e stack (`make e2e`): real API, worker, database and
 * ml-service; stub LLM gateway and fixture pages, so no LLM quota and no internet search.
 * PW_CHANNEL=chrome uses the installed Google Chrome instead of Playwright's bundled browser.
 */
export default defineConfig({
    testDir: "e2e",
    timeout: 240_000,
    expect: { timeout: 15_000 },
    workers: 1,
    fullyParallel: false,
    retries: 0,
    reporter: [["list"], ["html", { open: "never" }]],
    globalSetup: "./e2e/global-setup.ts",
    use: {
        ...devices["Desktop Chrome"],
        channel: process.env.PW_CHANNEL || undefined,
        baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:15273",
        trace: "retain-on-failure",
    },
});
