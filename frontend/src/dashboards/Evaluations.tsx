import { useState } from "react";

import { BarChartView, LineChartView, toPoints } from "@/admin/charts";
import {
    DAY_OPTIONS,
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
import { useEvaluations } from "@/admin/queries";

export function Evaluations() {
    const [days, setDays] = useState("30");
    const evals = useEvaluations(Number(days));
    const e = evals.data;
    return (
        <>
            <PageHeader title="Evaluations">
                <Select label="Period" value={days} onChange={setDays} options={DAY_OPTIONS} />
            </PageHeader>
            <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">
                Scores combine evidence checks with a model judge. A judge score is an estimate of
                quality, not proof that a report is factually correct.
            </p>
            <QueryState isLoading={evals.isLoading} error={evals.error} label="evaluations" />
            {e && (
                <>
                    <KpiGrid>
                        <KpiTile
                            label="Evaluated reports"
                            value={formatNumber(e.count)}
                            hint={`Last ${days} days`}
                        />
                        {Object.entries(e.bands).map(([band, n]) => (
                            <KpiTile key={band} label={band} value={formatNumber(n)} />
                        ))}
                    </KpiGrid>
                    <Section title="Overall score distribution">
                        <BarChartView
                            title="Overall score distribution"
                            data={toPoints(e.distribution, false)}
                            valueLabel="Reports"
                            labelHeader="Score range"
                            columns
                        />
                    </Section>
                    <Section title="Average score per day">
                        <LineChartView
                            title="Average overall score per day"
                            data={e.daily_avg.map((d) => ({
                                label: String(d.day),
                                value: Number(d.avg),
                            }))}
                            valueLabel="Average score"
                            domain={[0, 100]}
                        />
                    </Section>
                    <Section title="Most failed metrics">
                        <DataTable
                            caption="Most failed metrics"
                            rows={e.failing_metrics}
                            rowKey={(m) => String(m.name)}
                            empty="No metric failed in this period."
                            columns={[
                                {
                                    key: "name",
                                    header: "Metric",
                                    render: (m) => `${String(m.name)} · ${String(m.label)}`,
                                },
                                {
                                    key: "failed",
                                    header: "Failed",
                                    render: (m) => formatNumber(Number(m.failed)),
                                    numeric: true,
                                },
                                {
                                    key: "total",
                                    header: "Evaluated",
                                    render: (m) => formatNumber(Number(m.total)),
                                    numeric: true,
                                },
                                {
                                    key: "rate",
                                    header: "Failure rate",
                                    render: (m) =>
                                        formatPercent(
                                            Number(m.failed) / Math.max(1, Number(m.total)),
                                        ),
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
