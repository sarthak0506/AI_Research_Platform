import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { seed, setTheme, signIn } from "./helpers";

const PAGES = [
    { name: "new research", path: () => "/app/research/new", ready: "New research" },
    { name: "run", path: () => `/app/research/${seed().runId}`, ready: "Open report" },
    { name: "report", path: () => `/app/research/${seed().runId}/report`, ready: "References" },
    { name: "history", path: () => "/app/history", ready: "History" },
    { name: "memory", path: () => "/app/memory", ready: "Memory" },
    { name: "settings", path: () => "/app/settings", ready: "Settings" },
];

for (const theme of ["light", "dark"] as const) {
    test.describe(`${theme} theme`, () => {
        for (const p of PAGES) {
            test(`${p.name}: no serious accessibility violations`, async ({ page }) => {
                await signIn(page);
                await setTheme(page, theme);
                await page.goto(p.path());
                await expect(page.getByText(p.ready).first()).toBeVisible();
                const results = await new AxeBuilder({ page })
                    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
                    .analyze();
                const serious = results.violations
                    .filter((v) => v.impact === "serious" || v.impact === "critical")
                    .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
                expect(serious).toEqual([]);
            });
        }

        test("sign-in page: no serious accessibility violations", async ({ page }) => {
            await setTheme(page, theme);
            await page.goto("/login");
            const results = await new AxeBuilder({ page })
                .withTags(["wcag2a", "wcag2aa"])
                .analyze();
            expect(
                results.violations.filter((v) => v.impact === "serious" || v.impact === "critical"),
            ).toEqual([]);
        });
    });
}

test("keyboard: skip link moves focus to the main content", async ({ page }) => {
    await signIn(page);
    await page.goto("/app/history");
    await expect(page.getByRole("heading", { name: "History" })).toBeVisible();
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to content" });
    await expect(skip).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/#main$/);
});
