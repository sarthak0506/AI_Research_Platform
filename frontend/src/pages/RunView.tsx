import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import { AgentPipeline } from "@/components/research/AgentPipeline";
import { PlanEditor, type PlanInterrupt } from "@/components/research/PlanEditor";
import { describeEvent, pipelineFromEvents } from "@/components/research/pipeline";
import { ACTIVE, STATUS_LABEL, statusTone } from "@/components/research/status";
import { Badge, Button, Card, ErrorNote, Spinner } from "@/components/ui";
import { keys, useRun, useRunAction, useSources } from "@/lib/queries";
import { safeHref } from "@/lib/safe";
import { subscribeRunEvents, type RunEvent } from "@/services/sse";

const NO_EVENTS: RunEvent[] = [];
const REFRESH_ON = new Set(["status", "report_ready", "awaiting_input", "resumed", "cache_hit"]);

export function RunView() {
    const { runId = "" } = useParams();
    const run = useRun(runId);
    const sources = useSources(runId);
    const actions = useRunAction(runId);
    const client = useQueryClient();
    const [stream, setStream] = useState<{ runId: string; events: RunEvent[] }>({
        runId,
        events: [],
    });
    const events = stream.runId === runId ? stream.events : NO_EVENTS;
    const lastId = useRef<{ runId: string; id: string } | null>(null);
    const [streamError, setStreamError] = useState<unknown>(null);
    const status = run.data?.status;
    const live = status !== undefined && (ACTIVE.has(status) || status === "awaiting_input");

    useEffect(() => {
        // First visit: replay the run's events from the start, then follow it live. When the run
        // becomes live again (Resume), continue after the last event already shown.
        const controller = new AbortController();
        subscribeRunEvents(runId, {
            signal: controller.signal,
            lastEventId: lastId.current?.runId === runId ? lastId.current.id : undefined,
            onEvent: (event) => {
                lastId.current = { runId, id: event.id };
                setStream((prev) =>
                    prev.runId !== runId
                        ? { runId, events: [event] }
                        : prev.events.some((e) => e.id === event.id)
                          ? prev
                          : { runId, events: [...prev.events, event] },
                );
                if (REFRESH_ON.has(event.type))
                    void client.invalidateQueries({ queryKey: keys.run(runId) });
                if (event.type === "node_completed" && event.data.node === "rank_and_select")
                    void client.invalidateQueries({ queryKey: keys.sources(runId) });
            },
            onError: setStreamError,
        }).catch(setStreamError);
        return () => controller.abort();
    }, [runId, client, live]);

    const nodes = useMemo(() => pipelineFromEvents(events), [events]);
    const plan = useMemo(() => {
        if (status !== "awaiting_input") return null;
        const last = [...events].reverse().find((e) => e.type === "awaiting_input");
        const interrupt = last?.data.interrupt as PlanInterrupt | undefined;
        return interrupt?.type === "plan_approval" ? interrupt : null;
    }, [events, status]);

    if (run.isLoading) return <Spinner />;
    if (run.error || !run.data) return <ErrorNote error={run.error} />;
    const r = run.data;
    const resumable = r.status === "failed" || r.status === "cancelled";

    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-2xl font-semibold">{r.topic}</h1>
                <Badge tone={statusTone(r.status)}>{STATUS_LABEL[r.status] ?? r.status}</Badge>
                <Badge>{r.mode}</Badge>
            </div>
            {r.cache_hit && (
                <p role="status" className="rounded-md bg-sky-50 p-3 text-sm dark:bg-sky-950">
                    You asked this before: the report from that earlier run is shown, with no new
                    searches or model calls.
                </p>
            )}
            {r.fallback_used && (
                <p role="status" className="rounded-md bg-amber-50 p-3 text-sm dark:bg-amber-950">
                    A fallback model answered some steps because the main one was unavailable or out
                    of quota.
                </p>
            )}
            {r.warnings.length > 0 && (
                <ul className="rounded-md bg-amber-50 p-3 text-sm dark:bg-amber-950">
                    {r.warnings.map((w, i) => (
                        <li key={i}>{String(w.message ?? w.code ?? "warning")}</li>
                    ))}
                </ul>
            )}
            <div className="flex flex-wrap gap-2">
                {r.report_id && (
                    <Link
                        to={`/app/research/${r.id}/report`}
                        className="rounded-md bg-sky-700 px-3 py-2 text-sm font-medium text-white hover:bg-sky-800"
                    >
                        Open report
                    </Link>
                )}
                {(ACTIVE.has(r.status) || r.status === "awaiting_input") &&
                    r.status !== "cancelling" && (
                        <Button
                            variant="secondary"
                            onClick={() => actions.cancel.mutate()}
                            disabled={actions.cancel.isPending}
                        >
                            Cancel
                        </Button>
                    )}
                {resumable && (
                    <Button
                        onClick={() => actions.resume.mutate(undefined)}
                        disabled={actions.resume.isPending}
                    >
                        Resume
                    </Button>
                )}
            </div>
            <ErrorNote
                error={actions.cancel.error ?? (plan ? null : actions.resume.error) ?? streamError}
            />
            {plan && (
                <Card title="Review the plan">
                    <PlanEditor
                        plan={plan}
                        busy={actions.resume.isPending}
                        error={actions.resume.error}
                        onDecide={(decision, edits) =>
                            actions.resume.mutate({
                                decision,
                                edits: edits ? { sub_questions: edits } : null,
                            })
                        }
                    />
                </Card>
            )}
            <div className="grid gap-4 md:grid-cols-[16rem_1fr]">
                <Card title="Agents">
                    <AgentPipeline nodes={nodes} />
                    <p className="mt-3 text-xs text-slate-600 dark:text-slate-400">
                        {r.llm_calls} model calls ·{" "}
                        {(r.input_tokens + r.output_tokens).toLocaleString()} tokens
                    </p>
                </Card>
                <Card title="Activity">
                    {events.length === 0 ? (
                        <p className="text-sm text-slate-600 dark:text-slate-400">
                            {live ? "Waiting for the first step…" : "No activity recorded."}
                        </p>
                    ) : (
                        <ol
                            className="flex max-h-96 flex-col gap-1 overflow-y-auto text-sm"
                            aria-live="polite"
                            aria-label="Activity"
                            // a scrolling list must be reachable by keyboard to scroll it
                            tabIndex={0}
                        >
                            {events.map((e) => (
                                <li key={e.id} className="flex gap-2">
                                    <time
                                        className="shrink-0 text-xs tabular-nums text-slate-600 dark:text-slate-400"
                                        dateTime={e.ts}
                                    >
                                        {new Date(e.ts).toLocaleTimeString()}
                                    </time>
                                    <span>{describeEvent(e)}</span>
                                </li>
                            ))}
                        </ol>
                    )}
                </Card>
            </div>
            <Card
                title={`Sources (${sources.data?.filter((s) => s.selected).length ?? 0} selected)`}
            >
                {sources.data?.length ? (
                    <ul className="flex flex-col gap-2 text-sm">
                        {sources.data.map((s) => (
                            <li key={s.source_id} className="flex flex-wrap items-baseline gap-2">
                                {s.citation_number && (
                                    <Badge tone="info">[{s.citation_number}]</Badge>
                                )}
                                {safeHref(s.url) ? (
                                    <a
                                        href={safeHref(s.url)}
                                        target="_blank"
                                        rel="noopener noreferrer nofollow"
                                        className="text-sky-700 underline dark:text-sky-400"
                                    >
                                        {s.title || s.domain}
                                    </a>
                                ) : (
                                    <span>{s.title || s.domain}</span>
                                )}
                                <span className="text-xs text-slate-600 dark:text-slate-400">
                                    {s.domain} · {s.source_type}
                                    {s.published_at ? ` · ${s.published_at}` : ""}
                                </span>
                                {!s.selected && <Badge>not used</Badge>}
                            </li>
                        ))}
                    </ul>
                ) : (
                    <p className="text-sm text-slate-600 dark:text-slate-400">No sources yet.</p>
                )}
            </Card>
        </div>
    );
}
