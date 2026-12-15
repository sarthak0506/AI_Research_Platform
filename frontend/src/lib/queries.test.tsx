import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { keys, useStartResearch } from "@/lib/queries";

afterEach(() => vi.unstubAllGlobals());

describe("useStartResearch", () => {
    it("refreshes history and recent topics once the run is created", async () => {
        vi.stubGlobal(
            "fetch",
            vi.fn(
                async () =>
                    new Response(
                        JSON.stringify({ run_id: "r1", status: "queued", events_url: "" }),
                        {
                            status: 202,
                            headers: { "Content-Type": "application/json" },
                        },
                    ),
            ),
        );
        const client = new QueryClient();
        client.setQueryData(keys.recent, []);
        client.setQueryData(keys.runs, []);
        const wrapper = ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={client}>{children}</QueryClientProvider>
        );
        const { result } = renderHook(() => useStartResearch(), { wrapper });
        await act(() =>
            result.current.mutateAsync({
                body: { topic: "x y z", mode: "quick" },
                idempotencyKey: "k",
            }),
        );
        await waitFor(() => {
            expect(client.getQueryState(keys.recent)?.isInvalidated).toBe(true);
            expect(client.getQueryState(keys.runs)?.isInvalidated).toBe(true);
        });
    });
});
