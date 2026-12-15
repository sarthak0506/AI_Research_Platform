import { useState } from "react";

import { DataTable, PageHeader, QueryState, Section } from "@/admin/components";
import { useAliases, useGateway, useSetAlias, type AliasRow } from "@/admin/queries";
import { Badge, Button, ErrorNote } from "@/components/ui";

function AliasEditor({
    alias,
    profiles,
    onDone,
}: {
    alias: AliasRow;
    profiles: string[];
    onDone: () => void;
}) {
    const current = alias.chain.map((c) => c.profile ?? "");
    const [primary, setPrimary] = useState(current[0] ?? profiles[0] ?? "");
    const [fallbacks, setFallbacks] = useState<string[]>(current.slice(1));
    const [enabled, setEnabled] = useState(alias.enabled);
    const save = useSetAlias();
    const toggle = (p: string) =>
        setFallbacks((list) => (list.includes(p) ? list.filter((x) => x !== p) : [...list, p]));
    const submit = (body: Parameters<typeof save.mutate>[0]["body"]) =>
        save.mutate({ alias: alias.alias, body }, { onSuccess: onDone });
    return (
        <form
            className="mt-2 flex flex-col gap-3 rounded-md border border-slate-200 p-3 dark:border-slate-700"
            aria-label={`Change the models for ${alias.alias}`}
            onSubmit={(e) => {
                e.preventDefault();
                submit({
                    primary,
                    fallbacks: fallbacks.filter((f) => f !== primary),
                    enabled,
                    reset: false,
                });
            }}
        >
            <label className="flex flex-col gap-1 text-sm font-medium">
                Primary profile
                <select
                    value={primary}
                    onChange={(e) => setPrimary(e.target.value)}
                    className="rounded-md border border-slate-300 bg-white px-2 py-1.5 font-normal dark:border-slate-600 dark:bg-slate-950"
                >
                    {profiles.map((p) => (
                        <option key={p} value={p}>
                            {p}
                        </option>
                    ))}
                </select>
            </label>
            <fieldset className="text-sm">
                <legend className="font-medium">Fallbacks, in the order you tick them</legend>
                <div className="mt-1 flex flex-wrap gap-3">
                    {profiles
                        .filter((p) => p !== primary)
                        .map((p) => (
                            <label key={p} className="flex items-center gap-1">
                                <input
                                    type="checkbox"
                                    checked={fallbacks.includes(p)}
                                    onChange={() => toggle(p)}
                                />
                                {p}
                            </label>
                        ))}
                </div>
            </fieldset>
            <label className="flex items-center gap-2 text-sm">
                <input
                    type="checkbox"
                    checked={enabled}
                    onChange={(e) => setEnabled(e.target.checked)}
                />
                Enabled (when off, every call to this alias fails)
            </label>
            <ErrorNote error={save.error} />
            <div className="flex flex-wrap gap-2">
                <Button type="submit" disabled={save.isPending}>
                    Save override
                </Button>
                {alias.overridden && (
                    <Button
                        variant="secondary"
                        disabled={save.isPending}
                        onClick={() => submit({ enabled: true, reset: true })}
                    >
                        Back to the config file
                    </Button>
                )}
                <Button variant="ghost" onClick={onDone}>
                    Cancel
                </Button>
            </div>
        </form>
    );
}

export function Models() {
    const aliases = useAliases();
    const gateway = useGateway();
    const [editing, setEditing] = useState<string | null>(null);
    const profiles = gateway.data?.profiles.map((p) => p.profile) ?? [];
    return (
        <>
            <PageHeader title="Models" />
            <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">
                Each agent calls an alias; the alias picks a model profile and its fallbacks. An
                override here replaces the config file&apos;s choice within about ten seconds, for
                new calls only, and is recorded in the audit log.
            </p>
            <QueryState isLoading={aliases.isLoading} error={aliases.error} label="model aliases" />
            {aliases.data && (
                <Section title="Aliases">
                    <DataTable
                        caption="Model aliases"
                        rows={aliases.data}
                        rowKey={(a) => a.alias}
                        columns={[
                            { key: "alias", header: "Alias", render: (a) => a.alias },
                            {
                                key: "chain",
                                header: "Models, in order",
                                render: (a) =>
                                    a.error ? (
                                        <span className="text-red-800 dark:text-red-300">
                                            {a.error}
                                        </span>
                                    ) : (
                                        <ol className="list-decimal pl-4">
                                            {a.chain.map((c) => (
                                                <li key={c.profile}>
                                                    {c.profile}{" "}
                                                    <span className="text-slate-600 dark:text-slate-400">
                                                        ({c.model})
                                                    </span>
                                                </li>
                                            ))}
                                        </ol>
                                    ),
                            },
                            {
                                key: "state",
                                header: "State",
                                render: (a) => (
                                    <span className="flex flex-wrap gap-1">
                                        {!a.enabled && <Badge tone="bad">disabled</Badge>}
                                        {a.overridden ? (
                                            <Badge tone="warn">override</Badge>
                                        ) : (
                                            <Badge>config file</Badge>
                                        )}
                                    </span>
                                ),
                            },
                            {
                                key: "edit",
                                header: "Change",
                                render: (a) =>
                                    editing === a.alias ? (
                                        <AliasEditor
                                            alias={a}
                                            profiles={profiles}
                                            onDone={() => setEditing(null)}
                                        />
                                    ) : (
                                        <Button
                                            variant="secondary"
                                            aria-label={`Change the models for ${a.alias}`}
                                            disabled={profiles.length === 0}
                                            onClick={() => setEditing(a.alias)}
                                        >
                                            Change
                                        </Button>
                                    ),
                            },
                        ]}
                    />
                </Section>
            )}
        </>
    );
}
