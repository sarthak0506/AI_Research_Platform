import { useState } from "react";

import { BarChartView } from "@/admin/charts";
import {
    DAY_OPTIONS,
    DataTable,
    formatMs,
    formatNumber,
    formatPercent,
    formatUsd,
    KpiGrid,
    KpiTile,
    PageHeader,
    QueryState,
    Section,
    Select,
} from "@/admin/components";
import { useGateway, useUsage, type UsageRow } from "@/admin/queries";
import { Badge, formatDate, type Tone } from "@/components/ui";

const BREAKER_TONE: Record<string, Tone> = { closed: "good", half_open: "warn", open: "bad" };

function used(n: number, limit: number | undefined): string {
    return limit ? `${formatNumber(n)} / ${formatNumber(limit)}` : formatNumber(n);
}

function tokensByDay(rows: UsageRow[]) {
    const days = new Map<string, number>();
    for (const r of rows)
        days.set(r.day, (days.get(r.day) ?? 0) + r.input_tokens + r.output_tokens);
    return [...days.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([label, value]) => ({ label, value }));
}

export function Gateway() {
    const [days, setDays] = useState("7");
    const gateway = useGateway();
    const usage = useUsage(Number(days));
    const g = gateway.data;
    const rows = usage.data ?? [];
    const cost = rows.reduce((sum, r) => sum + r.est_cost_usd, 0);
    return (
        <>
            <PageHeader title="Gateway and models">
                <Select
                    label="Usage period"
                    value={days}
                    onChange={setDays}
                    options={DAY_OPTIONS}
                />
            </PageHeader>
            <QueryState
                isLoading={gateway.isLoading}
                error={gateway.error}
                label="gateway status"
            />
            {g && (
                <>
                    <KpiGrid>
                        <KpiTile
                            label="LLM calls"
                            value={formatNumber(g.calls_24h)}
                            hint="Last 24 hours"
                        />
                        <KpiTile
                            label="Fallback rate"
                            value={formatPercent(g.fallback_rate_24h, 1)}
                            hint="Completed calls, last 24 hours"
                        />
                        <KpiTile
                            label="Open breakers"
                            value={g.profiles.filter((p) => p.breaker === "open").length}
                        />
                        <KpiTile
                            label="Estimated cost"
                            value={formatUsd(cost)}
                            hint={`Last ${days} days`}
                        />
                    </KpiGrid>
                    <Section title="Model profiles">
                        <DataTable
                            caption="Model profiles"
                            rows={g.profiles}
                            rowKey={(p) => p.profile}
                            columns={[
                                { key: "profile", header: "Profile", render: (p) => p.profile },
                                { key: "model", header: "Model", render: (p) => p.model },
                                {
                                    key: "breaker",
                                    header: "Breaker",
                                    render: (p) => (
                                        <Badge tone={BREAKER_TONE[p.breaker] ?? "neutral"}>
                                            {p.breaker.replace("_", " ")}
                                        </Badge>
                                    ),
                                },
                                {
                                    key: "req",
                                    header: "Requests today",
                                    render: (p) => used(p.requests_today, p.limits.rpd),
                                    numeric: true,
                                },
                                {
                                    key: "tok",
                                    header: "Tokens today",
                                    render: (p) => used(p.tokens_today, p.limits.tpd),
                                    numeric: true,
                                },
                                {
                                    key: "remaining",
                                    header: "Provider says left",
                                    render: (p) =>
                                        Object.entries(p.remaining_reported)
                                            .map(
                                                ([k, v]) =>
                                                    `${k.replace("remaining_", "")}: ${formatNumber(v)}`,
                                            )
                                            .join(", ") || "—",
                                },
                                {
                                    key: "last",
                                    header: "Last call",
                                    render: (p) =>
                                        p.last_call_status
                                            ? `${p.last_call_status}, ${formatDate(p.last_call_at)}`
                                            : "—",
                                },
                            ]}
                        />
                    </Section>
                </>
            )}
            <QueryState isLoading={usage.isLoading} error={usage.error} label="LLM usage" />
            {usage.data && (
                <>
                    <Section title="Tokens per day">
                        <BarChartView
                            title="Tokens per day"
                            data={tokensByDay(rows)}
                            valueLabel="Tokens"
                            labelHeader="Day"
                            columns
                        />
                    </Section>
                    <Section title="Usage by day, alias and model">
                        <DataTable
                            caption="LLM usage by day, alias and model"
                            rows={rows}
                            rowKey={(r) => `${r.day}-${r.alias}-${r.model}`}
                            empty="No LLM calls in this period."
                            columns={[
                                { key: "day", header: "Day", render: (r) => r.day },
                                { key: "alias", header: "Alias", render: (r) => r.alias },
                                { key: "model", header: "Model", render: (r) => r.model },
                                {
                                    key: "calls",
                                    header: "Calls",
                                    render: (r) => formatNumber(r.calls),
                                    numeric: true,
                                },
                                {
                                    key: "errors",
                                    header: "Errors",
                                    render: (r) => formatNumber(r.errors),
                                    numeric: true,
                                },
                                {
                                    key: "in",
                                    header: "Tokens in",
                                    render: (r) => formatNumber(r.input_tokens),
                                    numeric: true,
                                },
                                {
                                    key: "out",
                                    header: "Tokens out",
                                    render: (r) => formatNumber(r.output_tokens),
                                    numeric: true,
                                },
                                {
                                    key: "p50",
                                    header: "p50",
                                    render: (r) => formatMs(r.p50_ms),
                                    numeric: true,
                                },
                                {
                                    key: "p95",
                                    header: "p95",
                                    render: (r) => formatMs(r.p95_ms),
                                    numeric: true,
                                },
                                {
                                    key: "cost",
                                    header: "Est. cost",
                                    render: (r) => formatUsd(r.est_cost_usd),
                                    numeric: true,
                                },
                            ]}
                        />
                    </Section>
                </>
            )}
        </>
    );
}
