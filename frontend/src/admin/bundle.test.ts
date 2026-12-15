// @vitest-environment node
/** The admin area and Recharts must not be in what a normal user downloads: build the app and
 * check every chunk reachable from the entry by static imports. */
import { fileURLToPath } from "node:url";

import { build, type Rollup } from "vite";
import { expect, it } from "vitest";

const ADMIN_ONLY = ["/src/admin/", "/src/dashboards/", "/node_modules/recharts/"];

it("admin bundle is a separate chunk", async () => {
    const root = fileURLToPath(new URL("../..", import.meta.url));
    const result = await build({
        root,
        configFile: `${root}/vite.config.ts`,
        logLevel: "silent",
        build: { write: false },
    });
    const outputs = (Array.isArray(result) ? result : [result]) as Rollup.RollupOutput[];
    const chunks = outputs
        .flatMap((r) => r.output)
        .filter((o): o is Rollup.OutputChunk => o.type === "chunk");
    const byName = new Map(chunks.map((c) => [c.fileName, c]));
    const entry = chunks.find((c) => c.isEntry);
    expect(entry).toBeDefined();

    const admin = chunks.find((c) => c.facadeModuleId?.endsWith("/src/admin/AdminApp.tsx"));
    expect(admin?.isDynamicEntry).toBe(true);

    const seen = new Set<string>();
    const stack = [entry!.fileName];
    while (stack.length) {
        const name = stack.pop()!;
        if (seen.has(name)) continue;
        seen.add(name);
        stack.push(...(byName.get(name)?.imports ?? []));
    }
    const eager = [...seen].flatMap((name) => byName.get(name)?.moduleIds ?? []);
    expect(eager.length).toBeGreaterThan(0);
    expect(eager.filter((id) => ADMIN_ONLY.some((part) => id.includes(part)))).toEqual([]);
}, 180_000);
