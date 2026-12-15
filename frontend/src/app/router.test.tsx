import { render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { routes } from "@/app/router";
import { setAccessToken } from "@/services/api";

function respond(user: { role: string } | null) {
    vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
            const ok = (body: unknown) =>
                new Response(JSON.stringify(body), {
                    status: 200,
                    headers: { "Content-Type": "application/json" },
                });
            if (url.endsWith("/auth/refresh"))
                return user
                    ? ok({ access_token: "t", expires_in: 900 })
                    : new Response("{}", { status: 401 });
            if (url.endsWith("/auth/me"))
                return ok({
                    id: "u1",
                    email: "person@example.org",
                    display_name: "",
                    role: user?.role,
                    is_active: true,
                    created_at: "2026-12-15T10:00:00Z",
                });
            if (url.includes("/memory/recent-queries")) return ok([]);
            return ok([]);
        }),
    );
}

function renderAt(path: string) {
    const router = createMemoryRouter(routes, { initialEntries: [path] });
    render(
        <Providers>
            <RouterProvider router={router} />
        </Providers>,
    );
    return router;
}

afterEach(() => {
    vi.unstubAllGlobals();
    setAccessToken(null);
});

describe("routing", () => {
    it("redirects anonymous users to /login", async () => {
        respond(null);
        const router = renderAt("/app/history");
        expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/login");
    });

    it("user cannot open /admin", async () => {
        respond({ role: "user" });
        const router = renderAt("/admin/users");
        expect(await screen.findByRole("heading", { name: "New research" })).toBeInTheDocument();
        expect(router.state.location.pathname).toBe("/app/research/new");
    });

    it("renders AppShell for a signed-in user", async () => {
        respond({ role: "user" });
        renderAt("/app/research/new");
        expect(await screen.findByRole("navigation", { name: "Main" })).toBeInTheDocument();
        expect(screen.getByText("person@example.org")).toBeInTheDocument();
        expect(screen.getByRole("link", { name: "History" })).toHaveAttribute(
            "href",
            "/app/history",
        );
    });
});
