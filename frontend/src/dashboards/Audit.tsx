import { useState } from "react";

import { DataTable, PageHeader, QueryState, Section, Select } from "@/admin/components";
import { useAudit } from "@/admin/queries";
import { formatDate } from "@/components/ui";

const ACTIONS = [
    "llm_alias_override",
    "llm_alias_override_reset",
    "user_updated",
    "cache_invalidated",
    "cache_entry_invalidated",
    "run_deleted",
    "memory_forgotten",
];

export function Audit() {
    const [action, setAction] = useState("");
    const audit = useAudit(action);
    return (
        <>
            <PageHeader title="Audit log">
                <Select
                    label="Action"
                    value={action}
                    onChange={setAction}
                    options={[
                        { value: "", label: "Any" },
                        ...ACTIONS.map((a) => ({ value: a, label: a })),
                    ]}
                />
            </PageHeader>
            <QueryState isLoading={audit.isLoading} error={audit.error} label="audit log" />
            {audit.data && (
                <Section title="Admin and data-deletion actions">
                    <DataTable
                        caption="Audit log"
                        rows={audit.data}
                        rowKey={(r) => r.id}
                        empty="Nothing recorded yet."
                        columns={[
                            { key: "at", header: "When", render: (r) => formatDate(r.created_at) },
                            {
                                key: "who",
                                header: "Who",
                                render: (r) => r.actor_email ?? "deleted user",
                            },
                            { key: "action", header: "Action", render: (r) => r.action },
                            {
                                key: "entity",
                                header: "On",
                                render: (r) => `${r.entity_type} ${r.entity_id ?? ""}`,
                            },
                            {
                                key: "details",
                                header: "Details",
                                render: (r) => (
                                    <code className="break-all text-xs">
                                        {JSON.stringify(r.details)}
                                    </code>
                                ),
                            },
                        ]}
                    />
                </Section>
            )}
        </>
    );
}
