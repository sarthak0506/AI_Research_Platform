import { DataTable, PageHeader, QueryState, Section } from "@/admin/components";
import { useErrors, useHealth, useLinks } from "@/admin/queries";
import { Badge, formatDate } from "@/components/ui";
import { safeHref } from "@/lib/safe";

export function System() {
    const health = useHealth();
    const links = useLinks();
    const errors = useErrors();
    const tools = links.data
        ? [
              { name: "Grafana dashboards", url: links.data.grafana },
              { name: "Langfuse traces", url: links.data.langfuse },
              { name: "Prometheus", url: links.data.prometheus },
          ].filter((t) => safeHref(t.url))
        : [];
    return (
        <>
            <PageHeader title="System" />
            <Section title="Service health">
                <QueryState
                    isLoading={health.isLoading}
                    error={health.error}
                    label="service health"
                />
                {health.data && (
                    <DataTable
                        caption="Service health"
                        rows={Object.entries(health.data.checks)}
                        rowKey={([name]) => name}
                        columns={[
                            { key: "name", header: "Service", render: ([name]) => name },
                            {
                                key: "state",
                                header: "State",
                                render: ([, value]) => (
                                    <Badge tone={value === "ok" ? "good" : "bad"}>{value}</Badge>
                                ),
                            },
                        ]}
                    />
                )}
            </Section>
            <Section title="Observability tools">
                <QueryState isLoading={links.isLoading} error={links.error} label="links" />
                {links.data && (
                    <>
                        <p className="mb-2 text-sm">
                            Tracing is {links.data.tracing_enabled ? "on" : "off"}. These tools run
                            in the optional observability profile (<code>make up-obs</code>); a link
                            only works while it is running.
                        </p>
                        {tools.length === 0 ? (
                            <p className="text-sm text-slate-600 dark:text-slate-400">
                                No tool links are configured.
                            </p>
                        ) : (
                            <ul className="list-disc pl-5 text-sm">
                                {tools.map((t) => (
                                    <li key={t.name}>
                                        <a
                                            href={safeHref(t.url)}
                                            target="_blank"
                                            rel="noreferrer noopener"
                                            className="text-sky-800 underline dark:text-sky-300"
                                        >
                                            {t.name}
                                        </a>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </>
                )}
            </Section>
            <Section title="Recent errors">
                <QueryState isLoading={errors.isLoading} error={errors.error} label="errors" />
                {errors.data && (
                    <DataTable
                        caption="Recent errors"
                        rows={errors.data}
                        rowKey={(e, i) => `${e.kind}-${e.at}-${i}`}
                        empty="No recent errors."
                        columns={[
                            { key: "at", header: "When", render: (e) => formatDate(e.at) },
                            { key: "kind", header: "Kind", render: (e) => e.kind },
                            { key: "code", header: "Code", render: (e) => e.code },
                            {
                                key: "msg",
                                header: "Message",
                                render: (e) => <span className="break-words">{e.message}</span>,
                            },
                        ]}
                    />
                )}
            </Section>
        </>
    );
}
