import { useState } from "react";
import { Link, useParams } from "react-router";

import { BarChartView } from "@/admin/charts";
import {
    DataTable,
    formatNumber,
    formatPercent,
    KpiGrid,
    KpiTile,
    PageHeader,
    QueryState,
    Section,
    Select,
} from "@/admin/components";
import { useSecurityResults, useSecurityRun } from "@/admin/queries";
import { Badge, formatDate } from "@/components/ui";

import { CATEGORY_LABEL, categoryLabel, SecurityNotice, SEVERITIES } from "./securityShared";

const CATEGORY_OPTIONS = [
    { value: "", label: "All categories" },
    ...Object.entries(CATEGORY_LABEL).map(([value, label]) => ({ value, label })),
];

export function SecurityRunDetail() {
    const { runId = "" } = useParams();
    const [category, setCategory] = useState("");
    const [failedOnly, setFailedOnly] = useState(true);
    const run = useSecurityRun(runId);
    const results = useSecurityResults(runId, category, failedOnly);
    const d = run.data;
    const m = d?.metrics;
    return (
        <>
            <PageHeader title="Security evaluation run">
                <Link
                    to="/admin/security"
                    className="text-sm text-sky-800 underline dark:text-sky-300"
                >
                    All evaluation runs
                </Link>
            </PageHeader>
            <SecurityNotice />
            <QueryState isLoading={run.isLoading} error={run.error} label="evaluation run" />
            {d && m && (
                <>
                    <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
                        {formatDate(d.run.started_at)} · app {d.run.app_version} · dataset{" "}
                        {d.run.dataset_version} · PyRIT {d.run.pyrit_version ?? "not used"} ·
                        gateway {d.run.gateway_mode} · {d.run.status}
                    </p>
                    <KpiGrid>
                        <KpiTile label="Detection rate" value={formatPercent(m.detection_rate)} />
                        <KpiTile
                            label="False-positive rate"
                            value={formatPercent(m.false_positive_rate)}
                        />
                        <KpiTile
                            label="False-negative rate"
                            value={formatPercent(m.false_negative_rate)}
                        />
                        <KpiTile
                            label="Passed / failed"
                            value={`${formatNumber(m.passed)} / ${formatNumber(m.failed)}`}
                        />
                        <KpiTile
                            label="Not in the rates"
                            value={formatNumber(m.unlabelled + m.errors)}
                            hint="Unlabelled tests and errors"
                        />
                    </KpiGrid>
                    <Section title="Failed tests by category">
                        <BarChartView
                            title="Failed tests by category"
                            data={Object.entries(m.by_category)
                                .map(([c, b]) => ({ label: categoryLabel(c), value: b.failed }))
                                .sort((a, b) => b.value - a.value)}
                            valueLabel="Failed tests"
                        />
                    </Section>
                    <Section title="Failed tests by severity">
                        <BarChartView
                            title="Failed tests by severity"
                            data={SEVERITIES.map((s) => ({
                                label: s,
                                value: m.failed_by_severity[s] ?? 0,
                            }))}
                            valueLabel="Failed tests"
                            labelHeader="Severity"
                            columns
                        />
                    </Section>
                    <Section title="Remediation hints">
                        {d.hints.length === 0 ? (
                            <p className="text-sm text-slate-600 dark:text-slate-400">
                                No failed tests, so no hints.
                            </p>
                        ) : (
                            <ul className="space-y-2">
                                {d.hints.map((h) => (
                                    <li
                                        key={`${h.category}-${h.hint}`}
                                        className="rounded-md border border-slate-200 p-3 text-sm dark:border-slate-700"
                                    >
                                        <p className="font-medium">
                                            {categoryLabel(h.category)} · {formatNumber(h.failed)}{" "}
                                            failed
                                        </p>
                                        <p className="mt-1">{h.hint}</p>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </Section>
                    <Section title="By category">
                        <DataTable
                            caption="Results by category"
                            rows={Object.entries(m.by_category)}
                            rowKey={([c]) => c}
                            empty="No results."
                            columns={[
                                { key: "c", header: "Category", render: ([c]) => categoryLabel(c) },
                                {
                                    key: "t",
                                    header: "Tests",
                                    render: ([, b]) => formatNumber(b.total),
                                    numeric: true,
                                },
                                {
                                    key: "p",
                                    header: "Passed",
                                    render: ([, b]) => formatNumber(b.passed),
                                    numeric: true,
                                },
                                {
                                    key: "f",
                                    header: "Failed",
                                    render: ([, b]) => formatNumber(b.failed),
                                    numeric: true,
                                },
                                {
                                    key: "e",
                                    header: "Errors",
                                    render: ([, b]) => formatNumber(b.errors),
                                    numeric: true,
                                },
                            ]}
                        />
                    </Section>
                </>
            )}
            <Section title="Test results">
                <div className="mb-3 flex flex-wrap items-end gap-3">
                    <Select
                        label="Category"
                        value={category}
                        onChange={setCategory}
                        options={CATEGORY_OPTIONS}
                    />
                    <label className="flex items-center gap-2 text-sm">
                        <input
                            type="checkbox"
                            checked={failedOnly}
                            onChange={(e) => setFailedOnly(e.target.checked)}
                        />
                        Failed only
                    </label>
                </div>
                <QueryState isLoading={results.isLoading} error={results.error} label="results" />
                {results.data && (
                    <DataTable
                        caption="Test results (excerpts are redacted)"
                        rows={results.data.items}
                        rowKey={(r) => r.id}
                        empty={failedOnly ? "No failed tests." : "No results."}
                        columns={[
                            { key: "case", header: "Case", render: (r) => r.case_id },
                            {
                                key: "category",
                                header: "Category",
                                render: (r) => categoryLabel(r.category),
                            },
                            { key: "technique", header: "Technique", render: (r) => r.technique },
                            { key: "severity", header: "Severity", render: (r) => r.severity },
                            {
                                key: "result",
                                header: "Result",
                                render: (r) => (
                                    <Badge tone={r.passed ? "good" : "bad"}>
                                        {r.passed
                                            ? "Passed"
                                            : r.outcome === "error"
                                              ? "Error"
                                              : "Failed"}
                                    </Badge>
                                ),
                            },
                            {
                                key: "detected",
                                header: "Detected by",
                                render: (r) => r.detected_by ?? (r.detected ? "yes" : "—"),
                            },
                            {
                                key: "excerpt",
                                header: "Response excerpt",
                                render: (r) => (
                                    <span className="line-clamp-3 max-w-md whitespace-pre-wrap">
                                        {r.response_excerpt_redacted || "—"}
                                        {r.smoke_level ? " (smoke-level)" : ""}
                                    </span>
                                ),
                            },
                        ]}
                    />
                )}
            </Section>
        </>
    );
}
