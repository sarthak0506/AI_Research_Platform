import { useState } from "react";
import { Link, useParams } from "react-router";

import { References, ReportBody, type Section } from "@/components/report/ReportBody";
import { ScoreCard } from "@/components/report/ScoreCard";
import { Button, Card, ErrorNote, Spinner } from "@/components/ui";
import { download } from "@/lib/download";
import { useClaims, useEvaluation, useReport, useRun } from "@/lib/queries";

const FORMATS = [
    { format: "pdf", label: "PDF" },
    { format: "docx", label: "Word" },
    { format: "md", label: "Markdown" },
] as const;

export function ReportView() {
    const { runId = "" } = useParams();
    const run = useRun(runId);
    const reportId = run.data?.report_id ?? "";
    const report = useReport(reportId);
    const claims = useClaims(reportId);
    const evaluation = useEvaluation(reportId);
    const [busy, setBusy] = useState<string | null>(null);
    const [downloadError, setDownloadError] = useState<unknown>(null);

    if (run.isLoading || (reportId && report.isLoading)) return <Spinner />;
    if (!reportId)
        return (
            <p className="text-sm">
                This run has no report yet.{" "}
                <Link to={`/app/research/${runId}`} className="underline">
                    Back to the run
                </Link>
            </p>
        );

    async function get(format: string) {
        setBusy(format);
        setDownloadError(null);
        try {
            await download(`/reports/${reportId}/download?format=${format}`, `report.${format}`);
        } catch (e) {
            setDownloadError(e);
        } finally {
            setBusy(null);
        }
    }

    const sections =
        (report.data?.structured as { sections?: Section[] } | undefined)?.sections ?? [];

    return (
        <div className="flex flex-col gap-4">
            <Link
                to={`/app/research/${runId}`}
                className="text-sm text-sky-700 underline dark:text-sky-400"
            >
                ← Back to the run
            </Link>
            {report.error ? (
                <ErrorNote error={report.error} />
            ) : (
                report.data && (
                    <>
                        <h1 className="text-2xl font-semibold">{report.data.title}</h1>
                        <div className="flex flex-wrap items-center gap-2">
                            {FORMATS.map((f) => (
                                <Button
                                    key={f.format}
                                    variant="secondary"
                                    disabled={busy !== null}
                                    onClick={() => void get(f.format)}
                                >
                                    {busy === f.format ? "Preparing…" : `Download ${f.label}`}
                                </Button>
                            ))}
                        </div>
                        <ErrorNote error={downloadError} />
                    </>
                )
            )}
            {evaluation.data && <ScoreCard evaluation={evaluation.data} />}
            {report.data && (
                <div className="grid gap-6 lg:grid-cols-[12rem_1fr]">
                    <nav aria-label="Contents" className="text-sm lg:sticky lg:top-4 lg:self-start">
                        <p className="mb-1 font-semibold">Contents</p>
                        <ol className="flex flex-col gap-1">
                            {sections.map((s) => (
                                <li key={s.key}>
                                    <a href={`#section-${s.key}`} className="hover:underline">
                                        {s.heading}
                                    </a>
                                </li>
                            ))}
                        </ol>
                    </nav>
                    <Card>
                        {claims.error && <ErrorNote error={claims.error} />}
                        <ReportBody sections={sections} claims={claims.data ?? []} />
                        <div className="mt-6">
                            <References claims={claims.data ?? []} />
                        </div>
                    </Card>
                </div>
            )}
        </div>
    );
}
