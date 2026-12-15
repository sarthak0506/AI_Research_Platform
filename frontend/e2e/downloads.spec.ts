import { readFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

import { seed, signIn } from "./helpers";

test.beforeEach(async ({ page }) => signIn(page));

const FORMATS = [
    { label: "Download PDF", magic: "%PDF", ext: ".pdf" },
    { label: "Download Word", magic: "PK", ext: ".docx" },
    { label: "Download Markdown", magic: "# ", ext: ".md" },
];

test("each report format downloads and is non-empty", async ({ page }) => {
    const { runId } = seed();
    await page.goto(`/app/research/${runId}/report`);
    for (const f of FORMATS) {
        const [file] = await Promise.all([
            page.waitForEvent("download"),
            page.getByRole("button", { name: f.label }).click(),
        ]);
        expect(file.suggestedFilename()).toMatch(new RegExp(`\\${f.ext}$`));
        const bytes = readFileSync((await file.path())!);
        expect(bytes.length).toBeGreaterThan(200);
        expect(bytes.subarray(0, f.magic.length).toString("latin1")).toBe(f.magic);
        await expect(page.getByRole("button", { name: f.label })).toBeEnabled();
    }
});
