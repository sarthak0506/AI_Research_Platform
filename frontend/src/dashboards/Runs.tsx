import { useState } from "react";
import { Link } from "react-router";

import {
    DataTable,
    formatNumber,
    formatUsd,
    PageHeader,
    QueryState,
    Section,
    Select,
} from "@/admin/components";
import { useActiveRuns, useAdminRuns } from "@/admin/queries";
import { Badge, formatDate } from "@/components/ui";
import { STATUS_LABEL, statusTone } from "@/components/research/status";

const STATUSES = [
    "",
    "queued",
    "running",
    "awaiting_input",
    "completed",
    "completed_with_warnings",
    "blocked",
    "failed",
    "cancelled",
];

function RunLink({ id, topic }: { id: string; topic: string }) {
    return (
        <Link to={`/admin/runs/${id}`} className="text-sky-800 underline dark:text-sky-300">
            {topic || id}
        </Link>
    );
}

export function Runs() {
    const [status, setStatus] = useState("");
    const [mode, setMode] = useState("");
    const active = useActiveRuns();
    const runs = useAdminRuns(status, mode);
    return (
        <>
            <PageHeader title="Runs" />
            <Section title="Active runs">
                <QueryState isLoading={active.isLoading} error={active.error} label="active runs" />
                {active.data && (
                    <DataTable
                        caption="Active runs"
                        rows={active.data}
                        rowKey={(r) => r.run_id}
                        empty="No run is working right now."
                        columns={[
                            {
                                key: "topic",
                                header: "Topic",
                                render: (r) => <RunLink id={r.run_id} topic={r.topic} />,
                            },
                            { key: "mode", header: "Mode", render: (r) => r.mode },
                            {
                                key: "status",
                                header: "Status",
                                render: (r) => (
                                    <Badge tone={statusTone(r.status)}>
                                        {STATUS_LABEL[r.status] ?? r.status}
                                    </Badge>
                                ),
                            },
                            {
                                key: "node",
                                header: "Current step",
                                render: (r) => r.current_node ?? "—",
                            },
                            {
                                key: "calls",
                                header: "LLM calls",
                                render: (r) => formatNumber(r.llm_calls),
                                numeric: true,
                            },
                            {
                                key: "started",
                                header: "Started",
                                render: (r) => formatDate(r.started_at),
                            },
                        ]}
                    />
                )}
            </Section>
            <Section
                title="Recent runs"
                actions={
                    <div className="flex gap-2">
                        <Select
                            label="Status"
                            value={status}
                            onChange={setStatus}
                            options={STATUSES.map((s) => ({ value: s, label: s || "Any" }))}
                        />
                        <Select
                            label="Mode"
                            value={mode}
                            onChange={setMode}
                            options={["", "quick", "standard", "deep"].map((m) => ({
                                value: m,
                                label: m || "Any",
                            }))}
                        />
                    </div>
                }
            >
                <QueryState isLoading={runs.isLoading} error={runs.error} label="runs" />
                {runs.data && (
                    <DataTable
                        caption="Recent runs"
                        rows={runs.data}
                        rowKey={(r) => r.run_id}
                        empty="No runs match these filters."
                        columns={[
                            {
                                key: "topic",
                                header: "Topic",
                                render: (r) => <RunLink id={r.run_id} topic={r.topic} />,
                            },
                            { key: "mode", header: "Mode", render: (r) => r.mode },
                            {
                                key: "status",
                                header: "Status",
                                render: (r) => (
                                    <Badge tone={statusTone(r.status)}>
                                        {STATUS_LABEL[r.status] ?? r.status}
                                    </Badge>
                                ),
                            },
                            {
                                key: "cache",
                                header: "Cache",
                                render: (r) => (r.cache_hit ? "hit" : "—"),
                            },
                            {
                                key: "tokens",
                                header: "Tokens",
                                render: (r) => formatNumber(r.tokens),
                                numeric: true,
                            },
                            {
                                key: "cost",
                                header: "Est. cost",
                                render: (r) => formatUsd(r.est_cost_usd),
                                numeric: true,
                            },
                            {
                                key: "created",
                                header: "Created",
                                render: (r) => formatDate(r.created_at),
                            },
                        ]}
                    />
                )}
            </Section>
        </>
    );
}
