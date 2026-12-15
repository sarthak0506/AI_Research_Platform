import { describe, expect, it } from "vitest";

import { describeEvent, pipelineFromEvents } from "@/components/research/pipeline";
import type { RunEvent } from "@/services/sse";

const ev = (id: string, type: string, data: Record<string, unknown>): RunEvent => ({
    id,
    type,
    run_id: "r",
    ts: "2026-12-15T10:00:00Z",
    data,
});

describe("pipelineFromEvents", () => {
    it("pipeline marks node completed on node_completed", () => {
        const nodes = pipelineFromEvents([
            ev("1", "node_started", { node: "plan_research" }),
            ev("2", "node_completed", { node: "plan_research", duration_ms: 1200 }),
        ]);
        expect(nodes.plan_research?.status).toBe("completed");
        expect(nodes.plan_research?.durationMs).toBe(1200);
        expect(nodes.write_report?.status).toBe("pending");
    });

    it("keeps a fan-out node running until every instance ends", () => {
        const events = [
            ev("1", "node_started", { node: "search_subquestion", sub_question_id: "a" }),
            ev("2", "node_started", { node: "search_subquestion", sub_question_id: "b" }),
            ev("3", "node_completed", { node: "search_subquestion", sub_question_id: "a" }),
        ];
        expect(pipelineFromEvents(events).search_subquestion?.status).toBe("running");
        events.push(
            ev("4", "node_completed", { node: "search_subquestion", sub_question_id: "b" }),
        );
        const done = pipelineFromEvents(events).search_subquestion;
        expect([done?.status, done?.started, done?.completed]).toEqual(["completed", 2, 2]);
    });

    it("marks a failed node", () => {
        const nodes = pipelineFromEvents([
            ev("1", "node_started", { node: "write_report" }),
            ev("2", "node_failed", { node: "write_report", error: "NodeError" }),
        ]);
        expect(nodes.write_report?.status).toBe("failed");
        expect(
            describeEvent(ev("2", "node_failed", { node: "write_report", error: "NodeError" })),
        ).toBe("Write report failed: NodeError");
    });
});
