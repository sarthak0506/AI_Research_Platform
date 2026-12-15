import { expect, test } from "@playwright/test";

import { TOPIC, uniqueEmail } from "./helpers";

test("register, research, live view, report, history, memory, settings, sign out", async ({
    page,
}) => {
    const email = uniqueEmail("flow");
    const password = `e2e-${crypto.randomUUID()}`; // pragma: allowlist secret (random, test-only)

    await page.goto("/app/research/new");
    await expect(page).toHaveURL(/\/login$/);
    await page.getByRole("link", { name: "Create one" }).click();
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByRole("heading", { name: "New research" })).toBeVisible();

    await page.getByLabel("Topic or question").fill(TOPIC);
    await page.getByRole("radio", { name: /Quick/ }).check();
    await page.getByRole("button", { name: "Start research" }).click();

    // Live view: the pipeline advances from the event stream, then the report link appears.
    await expect(page.getByRole("heading", { name: TOPIC })).toBeVisible();
    await expect(page.getByText("Plan", { exact: true })).toBeVisible();
    const open = page.getByRole("link", { name: "Open report" });
    await expect(open).toBeVisible({ timeout: 200_000 });
    await expect(page.getByText(/^Completed/).first()).toBeVisible();
    await open.click();

    await expect(page.getByRole("heading", { level: 1 })).toContainText("Evidence summary");
    await expect(page.getByRole("heading", { name: "Evidence checks" })).toBeVisible();
    await expect(
        page.getByRole("heading", { name: "Model assessment (not proof of accuracy)" }),
    ).toBeVisible();
    await page
        .getByRole("button", { name: /^Source \d+$/ })
        .first()
        .click();
    const popover = page.getByRole("dialog");
    await expect(popover).toContainText(/garden-[a-z]+\.example/);
    await page.keyboard.press("Escape");
    await expect(popover).toBeHidden();

    await page.getByRole("link", { name: "History" }).click();
    await expect(page.getByRole("link", { name: TOPIC })).toBeVisible();

    await page.getByRole("link", { name: "Memory" }).click();
    await expect(page.getByRole("list", { name: "Recent topics" })).toContainText(TOPIC);

    await page.getByRole("link", { name: "Settings" }).click();
    await expect(page.getByRole("main").getByText(email)).toBeVisible();
    await page.getByRole("main").getByRole("button", { name: "Switch to dark theme" }).click();
    await expect(page.getByRole("button", { name: "Switch to light theme" })).toHaveCount(2);
    await expect(page.locator("html")).toHaveClass(/dark/);
    await page.reload();
    await expect(page.locator("html")).toHaveClass(/dark/);

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await page.goto("/app/history");
    await expect(page).toHaveURL(/\/login$/);

    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password").fill(password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { name: "History" })).toBeVisible();
});
