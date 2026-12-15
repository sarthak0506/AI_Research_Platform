import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { Badge, Button, Card, ErrorNote, formatDate } from "@/components/ui";
import { useRecentQueries, useStartResearch, type ResearchIn } from "@/lib/queries";

const MODES: { value: ResearchIn["mode"]; label: string; text: string }[] = [
    { value: "quick", label: "Quick", text: "A few sub-questions and sources; a short report." },
    { value: "standard", label: "Standard", text: "More sources and a full 13-section report." },
    { value: "deep", label: "Deep", text: "The most sources and checks; uses the most quota." },
];

export function NewResearch() {
    const start = useStartResearch();
    const recent = useRecentQueries();
    const navigate = useNavigate();
    const [topic, setTopic] = useState("");
    const [mode, setMode] = useState<ResearchIn["mode"]>("quick");
    const [review, setReview] = useState(false);
    const [idempotencyKey, setIdempotencyKey] = useState(() => crypto.randomUUID());
    const length = topic.trim().length;
    const valid = length >= 3 && length <= 500;

    async function submit(event: FormEvent) {
        event.preventDefault();
        if (!valid) return;
        const created = await start.mutateAsync({
            body: { topic: topic.trim(), mode, require_plan_approval: review ? true : null },
            idempotencyKey,
        });
        setIdempotencyKey(crypto.randomUUID());
        navigate(`/app/research/${created.run_id}`);
    }

    return (
        <div className="flex flex-col gap-6">
            <h1 className="text-2xl font-semibold">New research</h1>
            <Card>
                <form
                    onSubmit={(e) => void submit(e).catch(() => undefined)}
                    className="flex flex-col gap-4"
                >
                    <div className="flex flex-col gap-1">
                        <label htmlFor="topic" className="text-sm font-medium">
                            Topic or question
                        </label>
                        <textarea
                            id="topic"
                            value={topic}
                            onChange={(e) => setTopic(e.target.value)}
                            rows={3}
                            maxLength={500}
                            aria-describedby="topic-hint"
                            className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-950"
                            placeholder="e.g. Impact of generative AI on employment in India"
                            required
                        />
                        <p id="topic-hint" className="text-xs text-slate-600 dark:text-slate-400">
                            3–500 characters ({length}). Sources found on the web are treated as
                            untrusted data.
                        </p>
                    </div>
                    <fieldset className="flex flex-col gap-2">
                        <legend className="mb-1 text-sm font-medium">Depth</legend>
                        {MODES.map((m) => (
                            <label key={m.value} className="flex items-start gap-2 text-sm">
                                <input
                                    type="radio"
                                    name="mode"
                                    value={m.value}
                                    checked={mode === m.value}
                                    onChange={() => setMode(m.value)}
                                    className="mt-1"
                                />
                                <span>
                                    <span className="font-medium">{m.label}</span> — {m.text}
                                </span>
                            </label>
                        ))}
                    </fieldset>
                    <label className="flex items-center gap-2 text-sm">
                        <input
                            type="checkbox"
                            checked={review}
                            onChange={(e) => setReview(e.target.checked)}
                        />
                        Let me review and edit the plan before searching
                    </label>
                    <ErrorNote error={start.error} />
                    <div>
                        <Button type="submit" disabled={!valid || start.isPending}>
                            {start.isPending ? "Starting…" : "Start research"}
                        </Button>
                    </div>
                </form>
            </Card>
            <Card title="Recent research">
                {recent.data?.length ? (
                    <ul className="flex flex-col gap-2">
                        {recent.data.map((q) => (
                            <li
                                key={q.run_id}
                                className="flex flex-wrap items-center gap-2 text-sm"
                            >
                                <Link
                                    className="text-sky-700 underline dark:text-sky-400"
                                    to={`/app/research/${q.run_id}`}
                                >
                                    {q.topic}
                                </Link>
                                <Badge>{q.mode}</Badge>
                                <span className="text-xs text-slate-600 dark:text-slate-400">
                                    {formatDate(q.at)}
                                </span>
                            </li>
                        ))}
                    </ul>
                ) : (
                    <p className="text-sm text-slate-600 dark:text-slate-400">
                        {recent.isLoading
                            ? "Loading…"
                            : "Nothing yet. Recent topics are kept for 7 days."}
                    </p>
                )}
            </Card>
        </div>
    );
}
