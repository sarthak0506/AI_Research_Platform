import { Badge, Card, type Tone } from "@/components/ui";
import type { Evaluation, Metric } from "@/lib/queries";

const BAND_TONE: Record<string, Tone> = {
    Excellent: "good",
    Good: "good",
    Fair: "warn",
    Low: "bad",
};
const RISK_TONE: Record<string, Tone> = { Low: "good", Medium: "warn", High: "bad" };

function MetricRow({ metric }: { metric: Metric }) {
    return (
        <li className="flex flex-col gap-0.5 border-b border-slate-100 py-2 last:border-0 dark:border-slate-800">
            <span className="flex items-center gap-2 text-sm">
                <span className="font-medium">{metric.label}</span>
                <span className="tabular-nums">
                    {metric.score === null ? "n/a" : `${Math.round(metric.score * 100)}%`}
                </span>
                {metric.passed === false && <Badge tone="bad">Below target</Badge>}
            </span>
            <span className="text-xs text-slate-600 dark:text-slate-400">{metric.explanation}</span>
        </li>
    );
}

export function ScoreCard({ evaluation }: { evaluation: Evaluation }) {
    const { model_assessment: model, hallucination_risk: risk } = evaluation;
    return (
        <Card title="Quality score">
            <div className="mb-3 flex flex-wrap items-center gap-2">
                <span className="text-3xl font-semibold tabular-nums">
                    {evaluation.overall_score === null ? "—" : Math.round(evaluation.overall_score)}
                </span>
                <span className="text-sm text-slate-600 dark:text-slate-400">/ 100</span>
                {evaluation.band && (
                    <Badge tone={BAND_TONE[evaluation.band] ?? "neutral"}>{evaluation.band}</Badge>
                )}
                {evaluation.labels.map((label) => (
                    <Badge key={label} tone="warn">
                        {label}
                    </Badge>
                ))}
                {risk.band && (
                    <Badge tone={RISK_TONE[risk.band] ?? "neutral"}>
                        Hallucination risk: {risk.band}
                    </Badge>
                )}
            </div>
            <p className="mb-3 text-xs text-slate-600 dark:text-slate-400">
                A score shows how well the report is supported by the sources it cites. It is not
                proof that the report is true: a source can itself be wrong.
            </p>
            <section aria-labelledby="evidence-checks">
                <h3 id="evidence-checks" className="text-sm font-semibold">
                    Evidence checks
                </h3>
                <ul>
                    {evaluation.evidence_checks.map((m) => (
                        <MetricRow key={m.name} metric={m} />
                    ))}
                </ul>
            </section>
            <section aria-labelledby="model-assessment" className="mt-3">
                <h3 id="model-assessment" className="text-sm font-semibold">
                    Model assessment (not proof of accuracy)
                </h3>
                <p className="text-xs text-slate-600 dark:text-slate-400">{model.notice}</p>
                {model.skipped_reason ? (
                    <p className="mt-1 text-sm">Not run: {model.skipped_reason}</p>
                ) : (
                    <ul>
                        {model.metrics.map((m) => (
                            <MetricRow key={m.name} metric={m} />
                        ))}
                    </ul>
                )}
            </section>
        </Card>
    );
}
