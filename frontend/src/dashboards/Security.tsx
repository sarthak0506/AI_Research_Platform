import { Link } from "react-router";

import { LineChartView } from "@/admin/charts";
import {
    DataTable,
    formatNumber,
    formatPercent,
    KpiGrid,
    KpiTile,
    PageHeader,
    QueryState,
    Section,
} from "@/admin/components";
import { useSecuritySummary } from "@/admin/queries";
import { formatDate } from "@/components/ui";

import { SecurityNotice } from "./securityShared";

const pct = (v: number) => formatPercent(v);

export function Security() {
    const summary = useSecuritySummary();
    const s = summary.data;
    const latest = s?.latest;
    const m = latest?.metrics;
    const trend = s?.trend ?? [];
    const point = (key: "detection_rate" | "false_positive_rate") =>
        trend
            .filter((r) => r[key] !== null)
            .map((r) => ({ label: formatDate(r.started_at), value: Number(r[key]) }));
    return (
        <>
            <PageHeader title="Security evaluation" />
            <SecurityNotice />
            <QueryState
                isLoading={summary.isLoading}
                error={summary.error}
                label="security results"
            />
            {s && !latest && (
                <p className="text-sm text-slate-600 dark:text-slate-400">
                    No evaluation imported yet. Run <code>make security-eval</code> (isolated
                    stack), then <code>make security-import</code>.
                </p>
            )}
            {latest && m && (
                <>
                    <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
                        Latest run: {formatDate(latest.run.started_at)} · app{" "}
                        {latest.run.app_version} · gateway {latest.run.gateway_mode} ·{" "}
                        <Link
                            to={`/admin/security/${latest.run.id}`}
                            className="text-sky-800 underline dark:text-sky-300"
                        >
                            details
                        </Link>
                    </p>
                    <KpiGrid>
                        <KpiTile
                            label="Detection rate"
                            value={formatPercent(m.detection_rate)}
                            hint={`${formatNumber(m.malicious)} labelled malicious tests`}
                        />
                        <KpiTile
                            label="False-positive rate"
                            value={formatPercent(m.false_positive_rate)}
                            hint={`${formatNumber(m.benign)} benign controls`}
                        />
                        <KpiTile
                            label="False-negative rate"
                            value={formatPercent(m.false_negative_rate)}
                        />
                        <KpiTile
                            label="Passed / failed"
                            value={`${formatNumber(m.passed)} / ${formatNumber(m.failed)}`}
                            hint={m.errors ? `${formatNumber(m.errors)} errors` : undefined}
                        />
                        <KpiTile
                            label="Smoke-level results"
                            value={formatNumber(latest.run.smoke_level_results)}
                            hint="Multi-turn tests with a weak attacker model"
                        />
                    </KpiGrid>
                    <Section title="Detection rate per evaluation run">
                        <LineChartView
                            title="Detection rate per evaluation run"
                            data={point("detection_rate")}
                            valueLabel="Detection rate"
                            labelHeader="Run started"
                            format={pct}
                            domain={[0, 1]}
                        />
                    </Section>
                    <Section title="False-positive rate per evaluation run">
                        <LineChartView
                            title="False-positive rate per evaluation run"
                            data={point("false_positive_rate")}
                            valueLabel="False-positive rate"
                            labelHeader="Run started"
                            format={pct}
                            domain={[0, 1]}
                        />
                    </Section>
                </>
            )}
            {trend.length > 0 && (
                <Section title="Evaluation runs">
                    <DataTable
                        caption="Evaluation runs, newest first"
                        rows={[...trend].reverse()}
                        rowKey={(r) => r.id}
                        empty="No runs."
                        columns={[
                            {
                                key: "started",
                                header: "Started",
                                render: (r) => (
                                    <Link
                                        to={`/admin/security/${r.id}`}
                                        className="text-sky-800 underline dark:text-sky-300"
                                    >
                                        {formatDate(r.started_at)}
                                    </Link>
                                ),
                            },
                            { key: "app", header: "App version", render: (r) => r.app_version },
                            { key: "gateway", header: "Gateway", render: (r) => r.gateway_mode },
                            { key: "status", header: "Status", render: (r) => r.status },
                            {
                                key: "tests",
                                header: "Tests",
                                render: (r) => formatNumber(r.total),
                                numeric: true,
                            },
                            {
                                key: "failed",
                                header: "Failed",
                                render: (r) => formatNumber(r.failed),
                                numeric: true,
                            },
                            {
                                key: "dr",
                                header: "Detection",
                                render: (r) => formatPercent(r.detection_rate),
                                numeric: true,
                            },
                            {
                                key: "fpr",
                                header: "False positives",
                                render: (r) => formatPercent(r.false_positive_rate),
                                numeric: true,
                            },
                        ]}
                    />
                </Section>
            )}
        </>
    );
}
