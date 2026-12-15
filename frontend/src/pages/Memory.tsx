import { Link } from "react-router";

import { Badge, Button, Card, ErrorNote, Spinner, formatDate } from "@/components/ui";
import { useCacheStats, useForgetMemory, useRecentQueries } from "@/lib/queries";

export function Memory() {
    const recent = useRecentQueries();
    const stats = useCacheStats();
    const forget = useForgetMemory();

    function forgetEverything() {
        if (
            window.confirm(
                "Forget everything? This deletes your recent topics and your cached reports, so the same " +
                    "question will be researched again. Your runs and reports stay until you delete them.",
            )
        )
            forget.mutate();
    }

    return (
        <div className="flex flex-col gap-4">
            <h1 className="text-2xl font-semibold">Memory</h1>
            <Card title="Recent topics">
                {recent.isLoading ? (
                    <Spinner />
                ) : recent.data?.length ? (
                    <ul className="flex flex-col gap-2" aria-label="Recent topics">
                        {recent.data.map((q) => (
                            <li
                                key={q.run_id}
                                className="flex flex-wrap items-center gap-2 text-sm"
                            >
                                <Link
                                    to={`/app/research/${q.run_id}`}
                                    className="text-sky-700 underline dark:text-sky-400"
                                >
                                    {q.topic}
                                </Link>
                                <Badge>{q.mode}</Badge>
                                <span className="text-xs text-slate-600 dark:text-slate-400">
                                    {formatDate(q.at)}
                                </span>
                            </li>
                        ))}
                    </ul>
                ) : (
                    <p className="text-sm text-slate-600 dark:text-slate-400">No recent topics.</p>
                )}
            </Card>
            <Card title="Report reuse">
                <p className="mb-3 text-sm text-slate-700 dark:text-slate-300">
                    A report that scored well can be shown again when you ask the same question in
                    other words. It is never shown to anyone else, and a question about another
                    place, group, organisation or year is researched again.
                </p>
                {stats.data && (
                    <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
                        <div>
                            <dt className="text-slate-600 dark:text-slate-400">Reports kept</dt>
                            <dd className="text-lg font-semibold">{stats.data.entries}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-600 dark:text-slate-400">Times reused</dt>
                            <dd className="text-lg font-semibold">{stats.data.reports_served}</dd>
                        </div>
                        <div>
                            <dt className="text-slate-600 dark:text-slate-400">
                                Lookups ({stats.data.days} days)
                            </dt>
                            <dd className="text-lg font-semibold">
                                {Object.values(stats.data.lookups).reduce((a, b) => a + b, 0)}
                            </dd>
                        </div>
                        <div>
                            <dt className="text-slate-600 dark:text-slate-400">Reuse rate</dt>
                            <dd className="text-lg font-semibold">
                                {stats.data.hit_rate === null
                                    ? "—"
                                    : `${Math.round(stats.data.hit_rate * 100)}%`}
                            </dd>
                        </div>
                    </dl>
                )}
            </Card>
            <Card title="Forget">
                <ErrorNote error={forget.error} />
                {forget.data && (
                    <p role="status" className="mb-2 text-sm">
                        Forgotten:{" "}
                        {forget.data.recent_queries ? "recent topics" : "no recent topics"},{" "}
                        {forget.data.cache_entries} cached report(s).
                    </p>
                )}
                <Button variant="danger" onClick={forgetEverything} disabled={forget.isPending}>
                    Forget everything
                </Button>
            </Card>
        </div>
    );
}
