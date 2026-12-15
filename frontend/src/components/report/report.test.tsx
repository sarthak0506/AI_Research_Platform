import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { References, ReportBody, type Section } from "@/components/report/ReportBody";
import { ScoreCard } from "@/components/report/ScoreCard";
import type { Claim, Evaluation } from "@/lib/queries";
import { safeHref } from "@/lib/safe";

const source = {
    number: 1,
    title: "Jobs report",
    publisher: "Example Institute",
    domain: "example.org",
    url: "https://example.org/jobs",
    published_at: "2025-06-17",
    source_type: "web",
};

const claims: Claim[] = [
    {
        id: "c1",
        section_key: "key_findings",
        ordinal: 1,
        text: "AI jobs grew 12%.",
        kind: "fact",
        verdict: "supported",
        confidence: 0.9,
        confidence_label: "High",
        issue_type: null,
        evidence: [{ finding_id: "f1", quote: "AI jobs grew 12% in 2024.", source }],
    },
];

const sections: Section[] = [
    {
        key: "key_findings",
        heading: "Key Findings",
        blocks: [
            {
                type: "paragraph",
                claims: [
                    {
                        kind: "fact",
                        text: "AI jobs grew 12%.",
                        claim_id: "c1",
                        finding_ids: ["f1"],
                    },
                    {
                        kind: "fact",
                        text: "<script>alert(1)</script> <b>bold</b>",
                        claim_id: "c2",
                        badge: "Unverified",
                    },
                ],
            },
        ],
    },
];

describe("report reader", () => {
    it("citation popover shows quote and source", async () => {
        render(<ReportBody sections={sections} claims={claims} />);
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        await userEvent.click(screen.getByRole("button", { name: "Source 1" }));
        const popover = screen.getByRole("dialog", { name: "Source 1" });
        expect(within(popover).getByText("“AI jobs grew 12% in 2024.”")).toBeInTheDocument();
        expect(within(popover).getByRole("link", { name: "Jobs report" })).toHaveAttribute(
            "href",
            "https://example.org/jobs",
        );
        expect(within(popover).getByText(/Claim confidence: High/)).toBeInTheDocument();
        await userEvent.keyboard("{Escape}");
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("raw html in markdown is not rendered", () => {
        const { container } = render(<ReportBody sections={sections} claims={claims} />);
        expect(container.querySelector("script")).toBeNull();
        expect(container.querySelector("b")).toBeNull();
        expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
        expect(screen.getByText("Unverified")).toBeInTheDocument();
    });

    it("references list cited sources by number", () => {
        render(<References claims={claims} />);
        expect(screen.getByRole("listitem")).toHaveTextContent(
            "Jobs report. Example Institute. 2025-06-17.",
        );
    });

    it("only http(s) source links are links", () => {
        expect(safeHref("https://example.org/a")).toBe("https://example.org/a");
        expect(safeHref("javascript:alert(1)")).toBeUndefined();
        expect(safeHref("data:text/html,x")).toBeUndefined();
        expect(safeHref("not a url")).toBeUndefined();
    });
});

describe("ScoreCard", () => {
    it("judge scores labelled Model assessment", () => {
        const evaluation = {
            id: "e1",
            run_id: "r1",
            report_id: "p1",
            overall_score: 81.5,
            band: "Good",
            labels: [],
            gates: {},
            hallucination_risk: { value: 0.05, band: "Low" },
            cache_eligible: true,
            eligibility_reasons: [],
            evaluator_version: "1.0",
            weights_version: 1,
            notes: [],
            created_at: "2026-12-15T10:00:00Z",
            failed_checks: [],
            evidence_checks: [
                {
                    name: "G",
                    label: "Grounding",
                    kind: "evidence",
                    score: 0.9,
                    weight: 0.25,
                    passed: true,
                    explanation: "9 of 10",
                    details: {},
                },
            ],
            model_assessment: {
                notice: "A language model's assessment, not a check of the facts.",
                skipped_reason: null,
                models: ["groq/openai/gpt-oss-20b"],
                metrics: [
                    {
                        name: "R",
                        label: "Relevance",
                        kind: "judge",
                        score: 0.75,
                        weight: 0.1,
                        passed: true,
                        explanation: "on topic",
                        details: {},
                    },
                ],
            },
        } as unknown as Evaluation;
        render(<ScoreCard evaluation={evaluation} />);
        const model = screen.getByRole("heading", {
            name: "Model assessment (not proof of accuracy)",
        });
        const modelSection = model.closest("section")!;
        expect(within(modelSection).getByText("Relevance")).toBeInTheDocument();
        const evidenceSection = screen
            .getByRole("heading", { name: "Evidence checks" })
            .closest("section")!;
        expect(within(evidenceSection).getByText("Grounding")).toBeInTheDocument();
        expect(within(evidenceSection).queryByText("Relevance")).not.toBeInTheDocument();
        expect(screen.getByText("82")).toBeInTheDocument();
    });
});
