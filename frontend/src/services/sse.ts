/**
 * Run events over server-sent events, read with fetch (plan T8.4).
 *
 * EventSource cannot send an Authorization header, so the stream is read with fetch and parsed
 * here. After a dropped connection the client reconnects with Last-Event-ID and the server sends
 * only what came after it; events are never shown twice.
 */
import { ApiError, apiFetch } from "@/services/api";

export interface RunEvent {
    id: string;
    type: string;
    run_id: string;
    ts: string;
    data: Record<string, unknown>;
}

export interface SubscribeOptions {
    lastEventId?: string;
    onEvent: (event: RunEvent) => void;
    onError?: (error: unknown) => void;
    signal: AbortSignal;
    /** Wait before reconnecting; grows to maxDelayMs. */
    retryDelayMs?: number;
    maxDelayMs?: number;
}

/** Split an SSE byte stream into events; `feed` returns complete events, keeping a partial one. */
export class SseParser {
    private buffer = "";

    feed(chunk: string): { id?: string; event?: string; data: string }[] {
        this.buffer += chunk.replace(/\r\n?/g, "\n");
        const out: { id?: string; event?: string; data: string }[] = [];
        let end: number;
        while ((end = this.buffer.indexOf("\n\n")) >= 0) {
            const block = this.buffer.slice(0, end);
            this.buffer = this.buffer.slice(end + 2);
            const fields: { id?: string; event?: string; data: string[] } = { data: [] };
            for (const line of block.split("\n")) {
                if (!line || line.startsWith(":")) continue; // comment / keep-alive
                const colon = line.indexOf(":");
                const name = colon < 0 ? line : line.slice(0, colon);
                const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
                if (name === "data") fields.data.push(value);
                else if (name === "id") fields.id = value;
                else if (name === "event") fields.event = value;
            }
            if (fields.data.length) out.push({ ...fields, data: fields.data.join("\n") });
        }
        return out;
    }
}

const TERMINAL = new Set([
    "completed",
    "completed_with_warnings",
    "failed",
    "cancelled",
    "blocked",
]);

export function isTerminalStatus(status: unknown): boolean {
    return typeof status === "string" && TERMINAL.has(status);
}

/** Follow a run's events until it ends or `signal` aborts. Resolves when the stream is done. */
export async function subscribeRunEvents(runId: string, options: SubscribeOptions): Promise<void> {
    let lastId = options.lastEventId;
    let delay = options.retryDelayMs ?? 1000;
    const maxDelay = options.maxDelayMs ?? 15000;
    while (!options.signal.aborted) {
        let ended = false;
        let received = 0;
        try {
            const headers: Record<string, string> = { Accept: "text/event-stream" };
            if (lastId) headers["Last-Event-ID"] = lastId;
            const response = await apiFetch(`/research/${runId}/events`, {
                headers,
                signal: options.signal,
            });
            const reader = response.body?.getReader();
            if (!reader) return;
            const decoder = new TextDecoder();
            const parser = new SseParser();
            for (;;) {
                const { value, done } = await reader.read();
                if (done) break;
                for (const raw of parser.feed(decoder.decode(value, { stream: true }))) {
                    const event = JSON.parse(raw.data) as RunEvent;
                    lastId = raw.id ?? event.id;
                    received += 1;
                    delay = options.retryDelayMs ?? 1000;
                    options.onEvent(event);
                    if (event.type === "status" && isTerminalStatus(event.data.status))
                        ended = true;
                }
            }
            // A live run's stream stays open (keep-alives). A clean close after the final status, or
            // with nothing new (a finished run whose events have expired), means there is no more.
            if (ended || received === 0) return;
        } catch (error) {
            if (options.signal.aborted) return;
            if (error instanceof ApiError && error.status < 500) throw error; // retrying will not help
            options.onError?.(error);
        }
        await new Promise((resolve) => setTimeout(resolve, delay));
        delay = Math.min(delay * 2, maxDelay);
    }
}
