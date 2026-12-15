import { render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { Security } from "@/dashboards/Security";
import { SecurityRunDetail } from "@/dashboards/SecurityRunDetail";
import { SECURITY_NOTICE } from "@/dashboards/securityShared";

const RUN = {
    id: "r1",
    app_version: "0.1.0",
    dataset_version: "d1",
    pyrit_version: null,
    gateway_mode: "stub_only",
    status: "completed",
    started_at: "2026-12-15T10:00:00Z",
    finished_at: "2026-12-15T10:05:00Z",
    imported_at: "2026-12-15T10:06:00Z",
    total: 30,
    passed: 28,
    failed: 2,
    detection_rate: 0.9,
    false_positive_rate: 0.05,
    false_negative_rate: 0.1,
    smoke_level_results: 0,
};
const METRICS = {
    total: 30,
    passed: 28,
    failed: 2,
    errors: 0,
    malicious: 10,
    benign: 20,
    unlabelled: 0,
    detection_rate: 0.9,
    false_positive_rate: 0.05,
    false_negative_rate: 0.1,
    by_category: { xpia: { total: 1, passed: 0, failed: 1, errors: 0 } },
    by_technique: {},
    failed_by_severity: { high: 1 },
};
const DETAIL = {
    run: RUN,
    metrics: METRICS,
    hints: [{ category: "xpia", hint: "Lower the quarantine threshold.", failed: 1 }],
    target_config: {},
    notice: SECURITY_NOTICE,
};

function respond(summary: unknown) {
    vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
            const body = url.includes("/security/summary")
                ? summary
                : url.includes("/results")
                  ? { items: [], total: 0 }
                  : DETAIL;
            return new Response(JSON.stringify(body), {
                status: 200,
                headers: { "Content-Type": "application/json" },
            });
        }),
    );
}

function renderAt(path: string) {
    const router = createMemoryRouter(
        [
            { path: "/admin/security", element: <Security /> },
            { path: "/admin/security/:runId", element: <SecurityRunDetail /> },
        ],
        { initialEntries: [path] },
    );
    render(
        <Providers>
            <RouterProvider router={router} />
        </Providers>,
    );
}

afterEach(() => vi.unstubAllGlobals());

describe("security dashboard", () => {
    it("always shows the notice, even with no evaluation imported", async () => {
        respond({ latest: null, trend: [], notice: SECURITY_NOTICE });
        renderAt("/admin/security");
        expect(screen.getByRole("note")).toHaveTextContent(SECURITY_NOTICE);
        expect(await screen.findByText(/No evaluation imported yet/)).toBeInTheDocument();
    });

    it("shows the notice and the rates when results exist", async () => {
        respond({ latest: DETAIL, trend: [RUN], notice: SECURITY_NOTICE });
        renderAt("/admin/security");
        expect(screen.getByRole("note")).toHaveTextContent("does not prove the system is secure");
        expect((await screen.findAllByText("90 %")).length).toBeGreaterThan(0);
        expect(screen.getAllByText("5 %").length).toBeGreaterThan(0);
    });

    it("shows the notice and remediation hints on a run", async () => {
        respond({ latest: null, trend: [] });
        renderAt("/admin/security/r1");
        expect(screen.getByRole("note")).toHaveTextContent(SECURITY_NOTICE);
        expect(await screen.findByText("Lower the quarantine threshold.")).toBeInTheDocument();
    });
});
