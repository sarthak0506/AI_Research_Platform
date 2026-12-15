import { expect, test } from "@playwright/test";

import { uniqueEmail } from "./helpers";

const EDITED = "How many community garden plots does Larkfield have now?";

test("plan review: edit and remove sub-questions, then the run uses the edited plan", async ({
    page,
}) => {
    const email = uniqueEmail("plan");
    const password = `e2e-${crypto.randomUUID()}`; // pragma: allowlist secret (random, test-only)
    expect(
        (await page.request.post("/api/v1/auth/register", { data: { email, password } })).ok(),
    ).toBe(true);
    expect(
        (await page.request.post("/api/v1/auth/login", { data: { email, password } })).ok(),
    ).toBe(true);

    await page.goto("/app/research/new");
    await page
        .getByLabel("Topic or question")
        .fill("Community gardens in Larkfield: plots and barriers");
    await page.getByRole("radio", { name: /Standard/ }).check();
    await page.getByLabel("Let me review and edit the plan before searching").check();
    await page.getByRole("button", { name: "Start research" }).click();

    // The run pauses after planning and the editor shows the proposed sub-questions.
    const runWithEdits = page.getByRole("button", { name: "Run with my edits" });
    await expect(runWithEdits).toBeVisible({ timeout: 120_000 });
    await expect(page.getByText(/^Waiting for you/).first()).toBeVisible();
    await page.getByRole("textbox", { name: "Sub-question 1", exact: true }).fill(EDITED);
    await page.getByRole("button", { name: "Remove sub-question 3" }).click();
    await expect(page.getByRole("textbox", { name: "Sub-question 3", exact: true })).toHaveCount(0);
    await runWithEdits.click();

    await expect(page.getByRole("link", { name: "Open report" })).toBeVisible({ timeout: 200_000 });

    // The run keeps the proposal and records the user's edit, which the searches followed.
    const runId = page.url().split("/").pop()!;
    const token = await page.evaluate(async () => {
        const res = await fetch("/api/v1/auth/refresh", {
            method: "POST",
            credentials: "same-origin",
        });
        return ((await res.json()) as { access_token: string }).access_token;
    });
    const run = (await (
        await page.request.get(`/api/v1/research/${runId}`, {
            headers: { Authorization: `Bearer ${token}` },
        })
    ).json()) as {
        status: string;
        plan: {
            sub_questions: unknown[];
            edited_by_user: { sub_questions: { q: string }[] };
        };
    };
    expect(run.status).toMatch(/^completed/);
    expect(run.plan.sub_questions).toHaveLength(3);
    const edited = run.plan.edited_by_user.sub_questions.map((s) => s.q);
    expect(edited).toHaveLength(2);
    expect(edited[0]).toBe(EDITED);
});
