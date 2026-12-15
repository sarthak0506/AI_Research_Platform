import { Link, useParams } from "react-router";

import {
    DataTable,
    formatMs,
    formatNumber,
    formatUsd,
    KpiGrid,
    KpiTile,
    PageHeader,
    QueryState,
    Section,
} from "@/admin/components";
import { useRunDetail } from "@/admin/queries";
import { Badge, formatDate } from "@/components/ui";
import { STATUS_LABEL, statusTone } from "@/components/research/status";
import { safeHref } from "@/lib/safe";

export function RunDetail() {
    const { runId = "" } = useParams();
    const detail = useRunDetail(runId);
    const d = detail.data;
    return (
        <>
            <PageHeader title="Run detail">
                <Link to="/admin/runs" className="text-sm text-sky-800 underline dark:text-sky-300">
                    All runs
                </Link>
            </PageHeader>
            <QueryState isLoading={detail.isLoading} error={detail.error} label="run" />
            {d && (
                <>
                    <Section title={d.run.topic || d.run.run_id}>
                        <div className="flex flex-wrap items-center gap-2 text-sm">
                            <Badge tone={statusTone(d.run.status)}>
                                {STATUS_LABEL[d.run.status] ?? d.run.status}
                            </Badge>
                            <span>{d.run.mode}</span>
                            <span>· created {formatDate(d.run.created_at)}</span>
                            {d.run.finished_at && (
                                <span>· finished {formatDate(d.run.finished_at)}</span>
                            )}
                            {d.run.cache_hit && <Badge tone="info">served from cache</Badge>}
                            {d.run.fallback_used && <Badge tone="warn">fallback model used</Badge>}
                        </div>
                        {d.error_message && (
                            <p className="mt-2 text-sm text-red-800 dark:text-red-300">
                                {d.run.error_code}: {d.error_message}
                            </p>
                        )}
                        {d.trace_url && safeHref(d.trace_url) && (
                            <p className="mt-2 text-sm">
                                <a
                                    href={safeHref(d.trace_url)}
                                    target="_blank"
                                    rel="noreferrer noopener"
                                    className="text-sky-800 underline dark:text-sky-300"
                                >
                                    Open the trace in Langfuse
                                </a>
                            </p>
                        )}
                    </Section>
                    <KpiGrid>
                        <KpiTile label="LLM calls" value={formatNumber(d.run.llm_calls)} />
                        <KpiTile label="Tokens" value={formatNumber(d.run.tokens)} />
                        <KpiTile label="Estimated cost" value={formatUsd(d.run.est_cost_usd)} />
                        <KpiTile label="Agent steps" value={formatNumber(d.agents.length)} />
                        <KpiTile label="Warnings" value={formatNumber(d.warnings.length)} />
                    </KpiGrid>
                    <Section title="Agent steps">
                        <DataTable
                            caption="Agent steps"
                            rows={d.agents}
                            rowKey={(a, i) => `${a.node}-${a.branch_key ?? ""}-${a.attempt}-${i}`}
                            columns={[
                                {
                                    key: "node",
                                    header: "Step",
                                    render: (a) =>
                                        a.branch_key ? `${a.node} (${a.branch_key})` : a.node,
                                },
                                {
                                    key: "status",
                                    header: "Status",
                                    render: (a) => (
                                        <Badge
                                            tone={
                                                a.status === "failed"
                                                    ? "bad"
                                                    : a.status === "completed"
                                                      ? "good"
                                                      : "neutral"
                                            }
                                        >
                                            {a.status}
                                        </Badge>
                                    ),
                                },
                                {
                                    key: "attempt",
                                    header: "Attempt",
                                    render: (a) => a.attempt,
                                    numeric: true,
                                },
                                {
                                    key: "time",
                                    header: "Duration",
                                    render: (a) => formatMs(a.duration_ms),
                                    numeric: true,
                                },
                                {
                                    key: "calls",
                                    header: "LLM calls",
                                    render: (a) => a.llm_calls,
                                    numeric: true,
                                },
                                {
                                    key: "tokens",
                                    header: "Tokens",
                                    render: (a) => formatNumber(a.input_tokens + a.output_tokens),
                                    numeric: true,
                                },
                                { key: "error", header: "Error", render: (a) => a.error ?? "" },
                            ]}
                        />
                    </Section>
                    <Section title="LLM calls">
                        <DataTable
                            caption="LLM calls"
                            rows={d.llm_calls}
                            rowKey={(c, i) => `${c.created_at}-${i}`}
                            empty="This run made no LLM calls."
                            columns={[
                                { key: "node", header: "Step", render: (c) => c.node },
                                { key: "alias", header: "Alias", render: (c) => c.alias },
                                { key: "model", header: "Model", render: (c) => c.model },
                                {
                                    key: "status",
                                    header: "Status",
                                    render: (c) => (
                                        <Badge tone={c.status === "ok" ? "good" : "bad"}>
                                            {c.http_status
                                                ? `${c.status} (${c.http_status})`
                                                : c.status}
                                        </Badge>
                                    ),
                                },
                                {
                                    key: "fallback",
                                    header: "Fallback",
                                    render: (c) => (c.fallback_used ? "yes" : "—"),
                                },
                                {
                                    key: "latency",
                                    header: "Latency",
                                    render: (c) => formatMs(c.latency_ms),
                                    numeric: true,
                                },
                                {
                                    key: "tokens",
                                    header: "Tokens in / out",
                                    render: (c) =>
                                        `${formatNumber(c.input_tokens)} / ${formatNumber(c.output_tokens)}`,
                                    numeric: true,
                                },
                            ]}
                        />
                    </Section>
                    {d.warnings.length > 0 && (
                        <Section title="Warnings">
                            <ul className="list-disc pl-5 text-sm">
                                {d.warnings.map((w, i) => (
                                    <li key={i}>
                                        {String(w.message ?? w.code ?? JSON.stringify(w))}
                                    </li>
                                ))}
                            </ul>
                        </Section>
                    )}
                </>
            )}
        </>
    );
}
