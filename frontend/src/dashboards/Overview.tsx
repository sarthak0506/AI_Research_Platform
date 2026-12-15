import { BarChartView, toPoints } from "@/admin/charts";
import {
    formatNumber,
    formatPercent,
    formatUsd,
    KpiGrid,
    KpiTile,
    PageHeader,
    QueryState,
    Section,
} from "@/admin/components";
import { useHealth, useOverview } from "@/admin/queries";
import { STATUS_LABEL } from "@/components/research/status";
import { Badge } from "@/components/ui";

export function Overview() {
    const overview = useOverview();
    const health = useHealth();
    const o = overview.data;
    return (
        <>
            <PageHeader title="Overview" />
            <QueryState isLoading={overview.isLoading} error={overview.error} label="overview" />
            {o && (
                <>
                    <KpiGrid>
                        <KpiTile label="Active runs" value={formatNumber(o.active_runs)} />
                        <KpiTile
                            label="Failed runs"
                            value={formatNumber(o.failed_runs_24h)}
                            hint="Last 24 hours"
                        />
                        <KpiTile
                            label="LLM calls"
                            value={formatNumber(o.llm_calls_24h)}
                            hint="Last 24 hours"
                        />
                        <KpiTile
                            label="LLM errors"
                            value={formatNumber(o.llm_errors_24h)}
                            hint="Last 24 hours"
                        />
                        <KpiTile
                            label="Tokens"
                            value={formatNumber(o.tokens_24h)}
                            hint="Last 24 hours"
                        />
                        <KpiTile
                            label="Estimated cost"
                            value={formatUsd(o.est_cost_usd_24h)}
                            hint="Last 24 hours"
                        />
                        <KpiTile
                            label="Cache hit rate"
                            value={formatPercent(o.cache_hit_rate_7d)}
                            hint="Last 7 days"
                        />
                        <KpiTile
                            label="Average quality score"
                            value={o.avg_overall_score_7d ?? "—"}
                            hint="Last 7 days, out of 100"
                        />
                        <KpiTile
                            label="Guardrail events"
                            value={formatNumber(o.guardrail_events_24h)}
                            hint="Last 24 hours"
                        />
                        <KpiTile label="Users" value={formatNumber(o.users)} />
                    </KpiGrid>
                    <Section title="Runs by status, last 24 hours">
                        <BarChartView
                            title="Runs by status, last 24 hours"
                            data={toPoints(o.runs_24h).map((p) => ({
                                ...p,
                                label: STATUS_LABEL[p.label] ?? p.label,
                            }))}
                            valueLabel="Runs"
                            labelHeader="Status"
                        />
                    </Section>
                </>
            )}
            <Section title="Service health">
                <QueryState
                    isLoading={health.isLoading}
                    error={health.error}
                    label="service health"
                />
                {health.data && (
                    <ul className="flex flex-wrap gap-2">
                        {Object.entries(health.data.checks).map(([name, value]) => (
                            <li key={name}>
                                <Badge tone={value === "ok" ? "good" : "bad"}>
                                    {name}: {value === "ok" ? "ok" : value}
                                </Badge>
                            </li>
                        ))}
                    </ul>
                )}
            </Section>
        </>
    );
}
