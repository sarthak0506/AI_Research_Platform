import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { admin, setTheme, signIn, tokenFor, uniqueEmail } from "./helpers";

const ADMIN_PAGES = [
    { path: "/admin", heading: "Overview" },
    { path: "/admin/runs", heading: "Runs" },
    { path: "/admin/agents", heading: "Agents" },
    { path: "/admin/gateway", heading: "Gateway and models" },
    { path: "/admin/memory", heading: "Memory and cache" },
    { path: "/admin/guardrails", heading: "Guardrails" },
    { path: "/admin/evaluations", heading: "Evaluations" },
    { path: "/admin/models", heading: "Models" },
    { path: "/admin/users", heading: "Users" },
    { path: "/admin/system", heading: "System" },
    { path: "/admin/audit", heading: "Audit log" },
];

async function seriousViolations(page: Page): Promise<string[]> {
    const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze();
    return results.violations
        .filter((v) => v.impact === "serious" || v.impact === "critical")
        .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

/** Every admin page loads its data (no error box), in both themes, without serious a11y issues. */
for (const theme of ["light", "dark"] as const) {
    test(`admin sees all admin pages (${theme})`, async ({ page }) => {
        const failed: string[] = [];
        page.on("response", (r) => {
            if (r.url().includes("/api/v1/") && r.status() >= 400)
                failed.push(`${r.status()} ${r.url()}`);
        });
        await signIn(page, admin());
        await setTheme(page, theme);
        for (const p of ADMIN_PAGES) {
            await page.goto(p.path);
            await expect(page.getByRole("heading", { level: 1, name: p.heading })).toBeVisible();
            await expect(page.getByRole("status").filter({ hasText: "Loading" })).toHaveCount(0, {
                timeout: 20_000,
            });
            await expect(page.getByRole("alert")).toHaveCount(0);
            expect(await seriousViolations(page), p.path).toEqual([]);
        }
        expect(failed).toEqual([]);
    });
}

test("admin drills into a run", async ({ page }) => {
    await signIn(page, admin());
    await page.goto("/admin/runs");
    const recent = page.getByRole("region", { name: "Recent runs" });
    await recent.getByRole("link").first().click();
    await expect(page.getByRole("heading", { level: 1, name: "Run detail" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Agent steps" })).toBeVisible();
    await expect(page.getByRole("region", { name: "LLM calls" })).toBeVisible();
});

test("user is redirected from /admin", async ({ page }) => {
    await signIn(page);
    await page.goto("/admin/users");
    await expect(page).toHaveURL(/\/app\/research\/new$/);
    await expect(page.getByRole("link", { name: "Admin" })).toHaveCount(0);
});

test("security_analyst sees guardrails only", async ({ page, request }) => {
    const analyst = { email: uniqueEmail("analyst"), password: "analyst-password-e2e-1" }; // pragma: allowlist secret
    const registered = await request.post("/api/v1/auth/register", { data: analyst });
    expect(registered.ok(), `register ${registered.status()}`).toBeTruthy();
    const { id } = (await registered.json()) as { id: string };
    const adminToken = await tokenFor(request, admin());
    const promoted = await request.patch(`/api/v1/users/${id}`, {
        data: { role: "security_analyst" },
        headers: { Authorization: `Bearer ${adminToken}` },
    });
    expect(promoted.ok(), `promote ${promoted.status()}`).toBeTruthy();

    await signIn(page, analyst);
    await page.goto("/app/research/new");
    await page.getByRole("link", { name: "Admin" }).click();
    await expect(page).toHaveURL(/\/admin\/guardrails$/);
    await expect(page.getByRole("heading", { level: 1, name: "Guardrails" })).toBeVisible();
    const nav = page.getByRole("navigation", { name: "Admin" });
    await expect(nav.getByRole("link")).toHaveText(["Guardrails", "Back to research"]);
    await page.goto("/admin/users");
    await expect(page).toHaveURL(/\/admin\/guardrails$/);

    const analystToken = await tokenFor(request, analyst);
    const forbidden = await request.get("/api/v1/admin/overview", {
        headers: { Authorization: `Bearer ${analystToken}` },
    });
    expect(forbidden.status()).toBe(403);
});
