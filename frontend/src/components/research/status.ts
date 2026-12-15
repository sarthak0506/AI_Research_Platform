import type { Tone } from "@/components/ui";

export const STATUS_LABEL: Record<string, string> = {
    queued: "Queued",
    running: "Running",
    awaiting_input: "Waiting for you",
    cancelling: "Cancelling",
    completed: "Completed",
    completed_with_warnings: "Completed with warnings",
    failed: "Failed",
    cancelled: "Cancelled",
    blocked: "Withheld",
};

export function statusTone(status: string): Tone {
    if (status === "completed") return "good";
    if (status === "completed_with_warnings" || status === "awaiting_input") return "warn";
    if (status === "failed" || status === "blocked") return "bad";
    if (status === "running" || status === "queued" || status === "cancelling") return "info";
    return "neutral";
}

export const ACTIVE = new Set(["queued", "running", "cancelling"]);
