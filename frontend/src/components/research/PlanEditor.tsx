import { useState } from "react";

import { Button, ErrorNote } from "@/components/ui";
import type { EditedSubQuestion } from "@/lib/queries";

export interface PlanInterrupt {
    type: "plan_approval";
    max_sub_questions: number;
    sub_questions: { id: string; question: string; queries: string[] }[];
}

interface Props {
    plan: PlanInterrupt;
    busy: boolean;
    error: unknown;
    onDecide: (decision: "approve" | "edit" | "reject", edits?: EditedSubQuestion[]) => void;
}

/** Edit, add or drop sub-questions before any search runs (spec §6.4 human in the loop). */
export function PlanEditor({ plan, busy, error, onDecide }: Props) {
    const [items, setItems] = useState(() =>
        plan.sub_questions.map((q) => ({
            id: q.id as string | null,
            question: q.question,
            queries: q.queries.join("\n"),
        })),
    );
    const valid =
        items.length > 0 && items.every((i) => i.question.trim().length >= 5 && i.queries.trim());
    const update = (index: number, patch: Partial<(typeof items)[number]>) =>
        setItems(items.map((item, i) => (i === index ? { ...item, ...patch } : item)));

    function approveEdits() {
        onDecide(
            "edit",
            items.map((i) => ({
                id: i.id,
                question: i.question.trim(),
                queries: i.queries
                    .split("\n")
                    .map((q) => q.trim())
                    .filter(Boolean)
                    .slice(0, 4),
            })),
        );
    }

    return (
        <div className="flex flex-col gap-3">
            <p className="text-sm">
                Review the plan. Edit a question or its searches (one per line), remove one, or add
                up to {plan.max_sub_questions} in all.
            </p>
            <ol className="flex flex-col gap-3">
                {items.map((item, index) => (
                    <li
                        key={index}
                        className="rounded-md border border-slate-200 p-3 dark:border-slate-700"
                    >
                        <label className="flex flex-col gap-1 text-sm">
                            Sub-question {index + 1}
                            <input
                                value={item.question}
                                maxLength={400}
                                onChange={(e) => update(index, { question: e.target.value })}
                                className="rounded-md border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-950"
                            />
                        </label>
                        <label className="mt-2 flex flex-col gap-1 text-sm">
                            Searches (up to 4)
                            <textarea
                                value={item.queries}
                                rows={2}
                                onChange={(e) => update(index, { queries: e.target.value })}
                                className="rounded-md border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-950"
                            />
                        </label>
                        <Button
                            variant="ghost"
                            className="mt-1"
                            aria-label={`Remove sub-question ${index + 1}`}
                            onClick={() => setItems(items.filter((_, i) => i !== index))}
                        >
                            Remove
                        </Button>
                    </li>
                ))}
            </ol>
            <div className="flex flex-wrap gap-2">
                <Button
                    variant="secondary"
                    disabled={items.length >= plan.max_sub_questions}
                    onClick={() => setItems([...items, { id: null, question: "", queries: "" }])}
                >
                    Add sub-question
                </Button>
            </div>
            <ErrorNote error={error} />
            <div className="flex flex-wrap gap-2">
                <Button disabled={busy} onClick={() => onDecide("approve")}>
                    Approve plan as proposed
                </Button>
                <Button disabled={busy || !valid} onClick={approveEdits}>
                    Run with my edits
                </Button>
                <Button variant="danger" disabled={busy} onClick={() => onDecide("reject")}>
                    Reject and stop
                </Button>
            </div>
        </div>
    );
}
