/** Derive the agent pipeline's state from run events (pure: unit-tested). */
import type { RunEvent } from "@/services/sse";

export const PIPELINE: { node: string; label: string; optional?: boolean }[] = [
    { node: "cache_lookup", label: "Check your earlier reports" },
    { node: "plan_research", label: "Plan" },
    { node: "approve_plan", label: "Plan review" },
    { node: "search_subquestion", label: "Search" },
    { node: "rank_and_select", label: "Rank sources" },
    { node: "summarize", label: "Extract findings" },
    { node: "synthesize", label: "Compare findings" },
    { node: "write_report", label: "Write report" },
    { node: "verify", label: "Verify claims" },
    { node: "targeted_search", label: "Fill evidence gaps", optional: true },
    { node: "persist", label: "Save report" },
    { node: "evaluate", label: "Score report" },
];

export type NodeStatus = "pending" | "running" | "completed" | "failed";

export interface NodeState {
    status: NodeStatus;
    started: number;
    completed: number;
    failed: number;
    durationMs: number;
}

export function pipelineFromEvents(events: RunEvent[]): Record<string, NodeState> {
    const out: Record<string, NodeState> = {};
    for (const { node } of PIPELINE)
        out[node] = { status: "pending", started: 0, completed: 0, failed: 0, durationMs: 0 };
    for (const event of events) {
        const node = typeof event.data.node === "string" ? event.data.node : null;
        if (!node || !out[node]) continue;
        const state = out[node];
        if (event.type === "node_started") state.started += 1;
        else if (event.type === "node_completed") {
            state.completed += 1;
            if (typeof event.data.duration_ms === "number")
                state.durationMs += event.data.duration_ms;
        } else if (event.type === "node_failed") state.failed += 1;
        else continue;
        // A fan-out node (search per sub-question) is running while any instance is.
        const open = state.started - state.completed - state.failed;
        state.status =
            open > 0
                ? "running"
                : state.failed > 0 && state.completed === 0
                  ? "failed"
                  : "completed";
    }
    return out;
}

const NODE_LABEL = Object.fromEntries(PIPELINE.map((p) => [p.node, p.label]));

/** One line for the timeline; unknown events still show their type. */
export function describeEvent(event: RunEvent): string {
    const d = event.data;
    const node = typeof d.node === "string" ? (NODE_LABEL[d.node] ?? d.node) : "";
    switch (event.type) {
        case "status":
            return `Status: ${String(d.status)}${d.error_code ? ` (${String(d.error_code)})` : ""}`;
        case "node_started":
            return `${node} started`;
        case "node_completed":
            return `${node} finished${typeof d.duration_ms === "number" ? ` in ${(d.duration_ms / 1000).toFixed(1)} s` : ""}`;
        case "node_failed":
            return `${node} failed${d.error ? `: ${String(d.error)}` : ""}`;
        case "budget_warning":
            return `Budget limit: ${String(d.reason ?? d.limit ?? "reached")}`;
        case "retry_scheduled":
            return `Retrying later: ${String(d.reason ?? "")}`;
        case "awaiting_input":
            return "Waiting for you to review the plan";
        case "resumed":
            return "Resumed";
        case "cache_hit":
            return "Served from your earlier report on the same question";
        case "report_ready":
            return "Report ready";
        case "evaluation_ready":
            return "Score ready";
        case "report_blocked":
        case "run_blocked":
            return "Report withheld: too few claims were supported by their sources";
        default:
            return event.type.replaceAll("_", " ");
    }
}
