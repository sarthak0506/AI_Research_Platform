import { useState } from "react";

import { BarChartView } from "@/admin/charts";
import {
    DAY_OPTIONS,
    DataTable,
    formatMs,
    formatNumber,
    PageHeader,
    QueryState,
    Section,
    Select,
} from "@/admin/components";
import { useAgentPerf } from "@/admin/queries";

export function Agents() {
    const [days, setDays] = useState("7");
    const perf = useAgentPerf(Number(days));
    const rows = perf.data ?? [];
    return (
        <>
            <PageHeader title="Agents">
                <Select label="Period" value={days} onChange={setDays} options={DAY_OPTIONS} />
            </PageHeader>
            <QueryState isLoading={perf.isLoading} error={perf.error} label="agent performance" />
            {perf.data && (
                <>
                    <Section title="95th percentile step time">
                        <BarChartView
                            title="95th percentile step time by agent"
                            data={rows
                                .filter((r) => r.p95_ms !== null)
                                .map((r) => ({ label: r.agent, value: r.p95_ms ?? 0 }))
                                .sort((a, b) => b.value - a.value)}
                            valueLabel="p95 time"
                            labelHeader="Agent"
                            format={formatMs}
                        />
                    </Section>
                    <Section title="Per agent">
                        <DataTable
                            caption="Agent performance"
                            rows={rows}
                            rowKey={(r) => r.agent}
                            empty="No agent ran in this period."
                            columns={[
                                { key: "agent", header: "Agent", render: (r) => r.agent },
                                {
                                    key: "n",
                                    header: "Steps",
                                    render: (r) => formatNumber(r.executions),
                                    numeric: true,
                                },
                                {
                                    key: "failed",
                                    header: "Failures",
                                    render: (r) => formatNumber(r.failures),
                                    numeric: true,
                                },
                                {
                                    key: "retries",
                                    header: "Retries",
                                    render: (r) => formatNumber(r.retries),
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
                                    key: "tokens",
                                    header: "Avg tokens",
                                    render: (r) => formatNumber(Math.round(r.avg_tokens)),
                                    numeric: true,
                                },
                                {
                                    key: "calls",
                                    header: "LLM calls",
                                    render: (r) => formatNumber(r.llm_calls),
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
