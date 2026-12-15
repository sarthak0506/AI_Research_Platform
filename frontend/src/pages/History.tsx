import { useMemo, useState } from "react";
import { Link } from "react-router";

import { STATUS_LABEL, ACTIVE, statusTone } from "@/components/research/status";
import { Badge, Button, Card, ErrorNote, Spinner, formatDate } from "@/components/ui";
import { useDeleteRun, useRuns, type Run } from "@/lib/queries";

export function History() {
    const runs = useRuns();
    const remove = useDeleteRun();
    const [text, setText] = useState("");
    const [status, setStatus] = useState("");
    const [mode, setMode] = useState("");
    const [since, setSince] = useState("");

    const shown = useMemo(() => {
        const needle = text.trim().toLowerCase();
        return (runs.data ?? []).filter(
            (r: Run) =>
                (!needle || r.topic.toLowerCase().includes(needle)) &&
                (!status || r.status === status) &&
                (!mode || r.mode === mode) &&
                (!since || r.created_at >= since),
        );
    }, [runs.data, text, status, mode, since]);

    async function confirmDelete(run: Run) {
        if (!window.confirm(`Delete "${run.topic}" and its report? This cannot be undone.`)) return;
        await remove.mutateAsync(run.id).catch(() => undefined);
    }

    return (
        <div className="flex flex-col gap-4">
            <h1 className="text-2xl font-semibold">History</h1>
            <Card>
                <div className="grid gap-3 sm:grid-cols-4">
                    <label className="flex flex-col gap-1 text-sm">
                        Search topics
                        <input
                            value={text}
                            onChange={(e) => setText(e.target.value)}
                            className="rounded-md border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-950"
                        />
                    </label>
                    <label className="flex flex-col gap-1 text-sm">
                        Status
                        <select
                            value={status}
                            onChange={(e) => setStatus(e.target.value)}
                            className="rounded-md border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-950"
                        >
                            <option value="">Any</option>
                            {Object.entries(STATUS_LABEL).map(([value, label]) => (
                                <option key={value} value={value}>
                                    {label}
                                </option>
                            ))}
                        </select>
                    </label>
                    <label className="flex flex-col gap-1 text-sm">
                        Depth
                        <select
                            value={mode}
                            onChange={(e) => setMode(e.target.value)}
                            className="rounded-md border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-950"
                        >
                            <option value="">Any</option>
                            <option value="quick">Quick</option>
                            <option value="standard">Standard</option>
                            <option value="deep">Deep</option>
                        </select>
                    </label>
                    <label className="flex flex-col gap-1 text-sm">
                        Since
                        <input
                            type="date"
                            value={since}
                            onChange={(e) => setSince(e.target.value)}
                            className="rounded-md border border-slate-300 px-2 py-1 dark:border-slate-600 dark:bg-slate-950"
                        />
                    </label>
                </div>
            </Card>
            <ErrorNote error={runs.error ?? remove.error} />
            {runs.isLoading ? (
                <Spinner />
            ) : shown.length === 0 ? (
                <p className="text-sm text-slate-600 dark:text-slate-400">No research matches.</p>
            ) : (
                <ul className="flex flex-col gap-2">
                    {shown.map((run) => (
                        <li key={run.id}>
                            <Card>
                                <div className="flex flex-wrap items-center gap-2">
                                    <Link
                                        to={`/app/research/${run.id}`}
                                        className="font-medium text-sky-700 underline dark:text-sky-400"
                                    >
                                        {run.topic}
                                    </Link>
                                    <Badge tone={statusTone(run.status)}>
                                        {STATUS_LABEL[run.status] ?? run.status}
                                    </Badge>
                                    <Badge>{run.mode}</Badge>
                                    {run.cache_hit && (
                                        <Badge tone="info">From your earlier report</Badge>
                                    )}
                                    <span className="text-xs text-slate-600 dark:text-slate-400">
                                        {formatDate(run.created_at)}
                                    </span>
                                    <span className="ml-auto flex gap-2">
                                        {run.report_id && (
                                            <Link
                                                to={`/app/research/${run.id}/report`}
                                                className="rounded-md px-3 py-2 text-sm text-sky-700 underline dark:text-sky-400"
                                            >
                                                Report
                                            </Link>
                                        )}
                                        <Button
                                            variant="secondary"
                                            disabled={ACTIVE.has(run.status) || remove.isPending}
                                            title={
                                                ACTIVE.has(run.status)
                                                    ? "Cancel the run before deleting it"
                                                    : undefined
                                            }
                                            onClick={() => void confirmDelete(run)}
                                        >
                                            Delete
                                        </Button>
                                    </span>
                                </div>
                            </Card>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}
