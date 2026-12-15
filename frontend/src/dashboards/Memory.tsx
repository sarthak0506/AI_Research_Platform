import { BarChartView, toPoints } from "@/admin/charts";
import {
    DataTable,
    formatBytes,
    formatNumber,
    formatPercent,
    KpiGrid,
    KpiTile,
    PageHeader,
    QueryState,
    Section,
} from "@/admin/components";
import {
    useCacheEntries,
    useInvalidateCache,
    useInvalidateEntry,
    useMemoryStats,
    useValkeyStats,
} from "@/admin/queries";
import { Button, ErrorNote, formatDate } from "@/components/ui";

export function Memory() {
    const valkey = useValkeyStats();
    const memory = useMemoryStats();
    const entries = useCacheEntries();
    const invalidate = useInvalidateCache();
    const dropOne = useInvalidateEntry();
    const v = valkey.data;
    const m = memory.data;
    const lookups = v ? v.keyspace_hits + v.keyspace_misses : 0;

    const purge = (staleOnly: boolean) => {
        const question = staleOnly
            ? "Invalidate cache entries made with an older pipeline, prompt or model version?"
            : "Invalidate every semantic cache entry? Users will get fresh research runs until the cache fills again.";
        if (window.confirm(question))
            invalidate.mutate({
                reason: staleOnly ? "admin_stale" : "admin_all",
                stale_only: staleOnly,
            });
    };

    return (
        <>
            <PageHeader title="Memory and cache" />
            <QueryState isLoading={valkey.isLoading} error={valkey.error} label="Valkey stats" />
            {v && (
                <>
                    <KpiGrid>
                        <KpiTile
                            label="Valkey memory"
                            value={formatBytes(v.used_memory)}
                            hint={v.maxmemory ? `of ${formatBytes(v.maxmemory)}` : "no limit set"}
                        />
                        <KpiTile label="Eviction policy" value={v.maxmemory_policy || "—"} />
                        <KpiTile
                            label="Evicted keys"
                            value={formatNumber(v.evicted_keys)}
                            hint="Since Valkey started"
                        />
                        <KpiTile
                            label="Key hit ratio"
                            value={formatPercent(lookups ? v.keyspace_hits / lookups : null)}
                        />
                        <KpiTile
                            label="Keys"
                            value={formatNumber(v.keys_scanned)}
                            hint={v.scan_truncated ? "Count stopped at the scan limit" : undefined}
                        />
                    </KpiGrid>
                    <Section title="Valkey keys by prefix">
                        <BarChartView
                            title="Valkey keys by prefix"
                            data={toPoints(v.keys_by_prefix)}
                            valueLabel="Keys"
                            labelHeader="Prefix"
                        />
                    </Section>
                </>
            )}
            <QueryState isLoading={memory.isLoading} error={memory.error} label="memory stats" />
            {m && (
                <>
                    <KpiGrid>
                        <KpiTile
                            label="Cache entries"
                            value={formatNumber(m.cache.entries_active)}
                            hint={`${formatNumber(m.cache.entries_invalidated)} invalidated, ${formatNumber(m.cache.entries_expired)} expired`}
                        />
                        <KpiTile
                            label="Cache hit ratio"
                            value={formatPercent(m.cache.hit_ratio)}
                            hint={`Last ${m.cache.days} days`}
                        />
                        <KpiTile
                            label="Near-miss ratio"
                            value={formatPercent(m.cache.near_miss_ratio)}
                            hint={`Last ${m.cache.days} days`}
                        />
                        <KpiTile
                            label="Recent-topic lists"
                            value={formatNumber(m.stm_recent_query_lists)}
                            hint="Short-term memory, one per user"
                        />
                        <KpiTile label="Long-term memory" value="Not built yet" />
                    </KpiGrid>
                    <Section title="Top similarity of cache lookups">
                        <BarChartView
                            title="Top similarity of cache lookups"
                            data={toPoints(m.cache.similarity_histogram, false)}
                            valueLabel="Lookups"
                            labelHeader="Similarity from"
                            columns
                        />
                    </Section>
                    <Section title="Lookup outcomes">
                        <BarChartView
                            title="Cache lookup reasons"
                            data={toPoints(m.cache.reasons)}
                            valueLabel="Lookups"
                            labelHeader="Reason"
                        />
                    </Section>
                    <Section title="Storage">
                        <DataTable
                            caption="Table sizes"
                            rows={Object.entries(m.storage_bytes)}
                            rowKey={([t]) => t}
                            columns={[
                                { key: "t", header: "Table", render: ([t]) => t },
                                {
                                    key: "s",
                                    header: "Size",
                                    render: ([, s]) => formatBytes(s),
                                    numeric: true,
                                },
                            ]}
                        />
                    </Section>
                </>
            )}
            <Section
                title="Semantic cache entries"
                actions={
                    <div className="flex gap-2">
                        <Button
                            variant="secondary"
                            onClick={() => purge(true)}
                            disabled={invalidate.isPending}
                        >
                            Invalidate stale entries
                        </Button>
                        <Button
                            variant="danger"
                            onClick={() => purge(false)}
                            disabled={invalidate.isPending}
                        >
                            Invalidate all
                        </Button>
                    </div>
                }
            >
                {invalidate.data && (
                    <p role="status" className="mb-2 text-sm">
                        Invalidated {formatNumber(invalidate.data.invalidated)} entries.
                    </p>
                )}
                <ErrorNote error={invalidate.error ?? dropOne.error} />
                <QueryState
                    isLoading={entries.isLoading}
                    error={entries.error}
                    label="cache entries"
                />
                {entries.data && (
                    <DataTable
                        caption="Semantic cache entries (metadata only)"
                        rows={entries.data}
                        rowKey={(e) => e.id}
                        empty="The cache is empty."
                        columns={[
                            { key: "mode", header: "Mode", render: (e) => e.mode },
                            {
                                key: "q",
                                header: "Quality",
                                render: (e) => Math.round(e.quality_score),
                                numeric: true,
                            },
                            { key: "fresh", header: "Freshness", render: (e) => e.freshness_class },
                            {
                                key: "hits",
                                header: "Hits",
                                render: (e) => formatNumber(e.hit_count),
                                numeric: true,
                            },
                            {
                                key: "created",
                                header: "Created",
                                render: (e) => formatDate(e.created_at),
                            },
                            {
                                key: "expires",
                                header: "Expires",
                                render: (e) => formatDate(e.expires_at),
                            },
                            {
                                key: "act",
                                header: "Action",
                                render: (e) => (
                                    <Button
                                        variant="ghost"
                                        aria-label={`Invalidate cache entry created ${formatDate(e.created_at)}`}
                                        disabled={dropOne.isPending}
                                        onClick={() => dropOne.mutate(e.id)}
                                    >
                                        Invalidate
                                    </Button>
                                ),
                            },
                        ]}
                    />
                )}
            </Section>
        </>
    );
}
