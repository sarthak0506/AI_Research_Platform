import { afterEach, describe, expect, it, vi } from "vitest";

import { setAccessToken } from "@/services/api";
import { SseParser, subscribeRunEvents, type RunEvent } from "@/services/sse";

function frame(id: string, type: string, data: Record<string, unknown> = {}): string {
    const body = JSON.stringify({ id, type, run_id: "r1", ts: "2026-12-15T10:00:00Z", data });
    return `id: ${id}\nevent: ${type}\ndata: ${body}\n\n`;
}

/** A response whose body yields the chunks, then either ends or fails (a dropped connection). */
function streamed(chunks: string[], drop = false): Response {
    const encoder = new TextEncoder();
    let i = 0;
    const body = new ReadableStream<Uint8Array>({
        pull(controller) {
            if (i < chunks.length) controller.enqueue(encoder.encode(chunks[i++]));
            else if (drop) controller.error(new TypeError("network error"));
            else controller.close();
        },
    });
    return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

afterEach(() => {
    vi.unstubAllGlobals();
    setAccessToken(null);
});

describe("SseParser", () => {
    it("splits events across chunks and skips keep-alives", () => {
        const parser = new SseParser();
        const whole = frame("1-0", "status", { status: "running" }) + ": keep-alive\n\n";
        expect(parser.feed(whole.slice(0, 20))).toEqual([]);
        const [event, ...rest] = parser.feed(whole.slice(20));
        expect(rest).toEqual([]);
        expect(event?.id).toBe("1-0");
        expect(event?.event).toBe("status");
        expect(JSON.parse(event?.data ?? "{}").data.status).toBe("running");
    });
});

describe("subscribeRunEvents", () => {
    it("sse client resumes from last event id after drop", async () => {
        setAccessToken("t");
        const lastIds: (string | null)[] = [];
        const responses = [
            streamed(
                [
                    frame("1-0", "node_started", { node: "plan_research" }),
                    frame("2-0", "node_completed", { node: "plan_research" }),
                ],
                true,
            ),
            streamed([frame("3-0", "status", { status: "completed" })]),
        ];
        vi.stubGlobal(
            "fetch",
            vi.fn(async (_url: string, init?: RequestInit) => {
                lastIds.push(new Headers(init?.headers).get("Last-Event-ID"));
                return responses.shift() ?? streamed([]);
            }),
        );
        const seen: RunEvent[] = [];
        const errors: unknown[] = [];
        await subscribeRunEvents("r1", {
            signal: new AbortController().signal,
            onEvent: (e) => seen.push(e),
            onError: (e) => errors.push(e),
            retryDelayMs: 1,
        });
        expect(seen.map((e) => e.id)).toEqual(["1-0", "2-0", "3-0"]);
        expect(lastIds).toEqual([null, "2-0"]);
        expect(errors).toHaveLength(1);
    });

    it("stops when a finished run's stream closes with nothing new", async () => {
        const fetchMock = vi.fn(async () => streamed([]));
        vi.stubGlobal("fetch", fetchMock);
        await subscribeRunEvents("r1", { signal: new AbortController().signal, onEvent: () => {} });
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });
});
