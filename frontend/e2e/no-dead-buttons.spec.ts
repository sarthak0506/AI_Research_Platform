import { expect, test, type Page } from "@playwright/test";

import { seed, signIn } from "./helpers";

test.beforeEach(async ({ page }) => signIn(page));

/**
 * Every enabled button must do something visible: send a request, navigate, open a dialog (a
 * confirm prompt counts and is dismissed, so nothing is deleted) or change the page. Each button
 * is clicked on a fresh load of the page so one click cannot hide another button's effect.
 */
const seen = { requests: 0, dialogs: 0 };

async function effectOf(page: Page, path: string, index: number): Promise<string> {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const button = page.locator("button:visible:enabled").nth(index);
    const label = (await button.getAttribute("aria-label")) ?? (await button.innerText()).trim();
    const before = { url: page.url(), html: await page.locator("body").innerHTML(), ...seen };
    await button.click();
    await page.waitForTimeout(600);
    const changed =
        page.url() !== before.url || (await page.locator("body").innerHTML()) !== before.html;
    const acted = seen.requests > before.requests || seen.dialogs > before.dialogs || changed;
    if (/\/login$/.test(page.url())) await signIn(page); // "Sign out" worked; carry on signed in
    return acted ? "" : label;
}

const paths = () => [
    "/app/research/new",
    `/app/research/${seed().runId}`,
    `/app/research/${seed().runId}/report`,
    "/app/history",
    "/app/memory",
    "/app/settings",
];

test("no dead buttons", async ({ page }) => {
    // One handler each for the whole test: confirm prompts are dismissed, so nothing is deleted.
    page.on("request", () => (seen.requests += 1));
    page.on("download", () => (seen.requests += 1));
    page.on("dialog", (dialog) => {
        seen.dialogs += 1;
        void dialog.dismiss();
    });
    const dead: string[] = [];
    for (const path of paths()) {
        await page.goto(path);
        await page.waitForLoadState("networkidle");
        const count = await page.locator("button:visible:enabled").count();
        expect(count, `${path} has buttons`).toBeGreaterThan(0);
        for (let i = 0; i < count; i++) {
            const label = await effectOf(page, path, i);
            if (label) dead.push(`${path}: "${label}"`);
        }
    }
    expect(dead).toEqual([]);
});

test("every link points somewhere", async ({ page }) => {
    const empty: string[] = [];
    for (const path of paths()) {
        await page.goto(path);
        await page.waitForLoadState("networkidle");
        for (const link of await page.locator("a:visible").all()) {
            const href = await link.getAttribute("href");
            if (!href || href === "#") empty.push(`${path}: ${(await link.innerText()).trim()}`);
        }
    }
    expect(empty).toEqual([]);
});
