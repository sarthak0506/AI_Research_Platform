import { useState } from "react";

import { BarChartView, toPoints } from "@/admin/charts";
import {
    DAY_OPTIONS,
    DataTable,
    formatNumber,
    KpiGrid,
    KpiTile,
    PageHeader,
    QueryState,
    Section,
    Select,
} from "@/admin/components";
import { useGuardrailEvents } from "@/admin/queries";
import { Badge, formatDate, type Tone } from "@/components/ui";

const ACTION_TONE: Record<string, Tone> = {
    flag: "info",
    mask: "neutral",
    quarantine: "warn",
    block: "bad",
};
const any = (values: string[]) => [
    { value: "", label: "Any" },
    ...values.map((v) => ({ value: v, label: v })),
];

export function Guardrails() {
    const [days, setDays] = useState("7");
    const [stage, setStage] = useState("");
    const [action, setAction] = useState("");
    const events = useGuardrailEvents({ days, stage, action });
    const e = events.data;
    return (
        <>
            <PageHeader title="Guardrails">
                <Select label="Period" value={days} onChange={setDays} options={DAY_OPTIONS} />
                <Select
                    label="Stage"
                    value={stage}
                    onChange={setStage}
                    options={any(["input", "retrieved", "tool", "output"])}
                />
                <Select
                    label="Action"
                    value={action}
                    onChange={setAction}
                    options={any(["flag", "mask", "quarantine", "block"])}
                />
            </PageHeader>
            <QueryState
                isLoading={events.isLoading}
                error={events.error}
                label="guardrail events"
            />
            {e && (
                <>
                    <KpiGrid>
                        <KpiTile
                            label="Events"
                            value={formatNumber(e.total)}
                            hint={`Last ${days} days`}
                        />
                        <KpiTile label="Blocked" value={formatNumber(e.by_action.block ?? 0)} />
                        <KpiTile
                            label="Quarantined"
                            value={formatNumber(e.by_action.quarantine ?? 0)}
                        />
                        <KpiTile label="Masked" value={formatNumber(e.by_action.mask ?? 0)} />
                        <KpiTile label="Flagged" value={formatNumber(e.by_action.flag ?? 0)} />
                    </KpiGrid>
                    <div className="grid gap-4 md:grid-cols-2">
                        <Section title="By stage">
                            <BarChartView
                                title="Guardrail events by stage"
                                data={toPoints(e.by_stage)}
                                valueLabel="Events"
                                labelHeader="Stage"
                            />
                        </Section>
                        <Section title="By detector">
                            <BarChartView
                                title="Guardrail events by detector"
                                data={toPoints(e.by_detector)}
                                valueLabel="Events"
                                labelHeader="Detector"
                            />
                        </Section>
                    </div>
                    <Section title="Latest events">
                        <DataTable
                            caption="Latest guardrail events"
                            rows={e.events}
                            rowKey={(ev) => ev.id}
                            empty="No guardrail events match these filters."
                            columns={[
                                {
                                    key: "at",
                                    header: "When",
                                    render: (ev) => formatDate(ev.created_at),
                                },
                                { key: "stage", header: "Stage", render: (ev) => ev.stage },
                                {
                                    key: "action",
                                    header: "Action",
                                    render: (ev) => (
                                        <Badge tone={ACTION_TONE[ev.action] ?? "neutral"}>
                                            {ev.action}
                                        </Badge>
                                    ),
                                },
                                {
                                    key: "detector",
                                    header: "Detector",
                                    render: (ev) => `${ev.detector} · ${ev.rule}`,
                                },
                                {
                                    key: "score",
                                    header: "Score",
                                    render: (ev) => (ev.score === null ? "—" : ev.score.toFixed(2)),
                                    numeric: true,
                                },
                                {
                                    key: "excerpt",
                                    header: "Excerpt (masked)",
                                    render: (ev) => (
                                        <span className="break-all">{ev.excerpt ?? "—"}</span>
                                    ),
                                },
                            ]}
                        />
                    </Section>
                </>
            )}
        </>
    );
}
