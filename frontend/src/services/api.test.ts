import { afterEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";

import { ApiError, api, apiParsed, getAccessToken, setAccessToken } from "@/services/api";

function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: {
            "Content-Type": status >= 400 ? "application/problem+json" : "application/json",
        },
    });
}

afterEach(() => {
    vi.unstubAllGlobals();
    setAccessToken(null);
});

describe("api client", () => {
    it("refreshes once on 401 then retries", async () => {
        setAccessToken("expired");
        const seen: string[] = [];
        const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
            const auth = new Headers(init?.headers).get("Authorization") ?? "";
            seen.push(`${init?.method ?? "GET"} ${url} ${auth}`);
            if (url.endsWith("/auth/refresh"))
                return json(200, { access_token: "fresh", expires_in: 900 });
            return auth === "Bearer fresh"
                ? json(200, { ok: true })
                : json(401, { title: "Unauthorized" });
        });
        vi.stubGlobal("fetch", fetchMock);
        await expect(api("/research")).resolves.toEqual({ ok: true });
        expect(seen).toEqual([
            "GET /api/v1/research Bearer expired",
            "POST /api/v1/auth/refresh ",
            "GET /api/v1/research Bearer fresh",
        ]);
        expect(getAccessToken()).toBe("fresh");
    });

    it("logs out on refresh failure", async () => {
        setAccessToken("expired");
        vi.stubGlobal(
            "fetch",
            vi.fn(async () => json(401, { title: "Invalid refresh token", trace_id: "abc" })),
        );
        const error = await api("/research").catch((e: unknown) => e);
        expect(error).toBeInstanceOf(ApiError);
        expect((error as ApiError).status).toBe(401);
        expect((error as ApiError).traceId).toBe("abc");
        expect(getAccessToken()).toBeNull();
    });

    it("surfaces problem+json title, detail and trace id", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn(async () =>
                json(409, {
                    title: "Run is still working",
                    detail: "Cancel it first.",
                    trace_id: "t1",
                }),
            ),
        );
        const error = (await api("/research/x", { method: "DELETE" }).catch(
            (e: unknown) => e,
        )) as ApiError;
        expect([error.status, error.title, error.detail, error.traceId]).toEqual([
            409,
            "Run is still working",
            "Cancel it first.",
            "t1",
        ]);
    });

    it("rejects payload failing zod", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn(async () => json(200, { id: 5 })),
        );
        await expect(apiParsed("/auth/me", z.object({ id: z.string() }))).rejects.toThrow();
    });
});
