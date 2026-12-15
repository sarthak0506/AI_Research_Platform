import { DataTable, PageHeader, QueryState, Section } from "@/admin/components";
import { useSetUser, useUsers } from "@/admin/queries";
import { Badge, Button, ErrorNote, formatDate } from "@/components/ui";
import { useAuth } from "@/services/auth";

const ROLES = ["user", "admin", "security_analyst"] as const;

export function Users() {
    const users = useUsers();
    const update = useSetUser();
    const { state } = useAuth();
    const me = state.status === "signed_in" ? state.user.id : "";
    return (
        <>
            <PageHeader title="Users" />
            <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">
                Role and access changes take effect on the user&apos;s next request and are recorded
                in the audit log. You cannot change your own account here.
            </p>
            <ErrorNote error={update.error} />
            <QueryState isLoading={users.isLoading} error={users.error} label="users" />
            {users.data && (
                <Section title="Accounts">
                    <DataTable
                        caption="User accounts"
                        rows={users.data}
                        rowKey={(u) => String(u.id)}
                        columns={[
                            { key: "email", header: "Email", render: (u) => u.email },
                            {
                                key: "role",
                                header: "Role",
                                render: (u) => (
                                    <select
                                        aria-label={`Role for ${u.email}`}
                                        value={u.role}
                                        disabled={String(u.id) === me || update.isPending}
                                        onChange={(e) =>
                                            update.mutate({
                                                id: String(u.id),
                                                body: {
                                                    role: e.target.value as (typeof ROLES)[number],
                                                },
                                            })
                                        }
                                        className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-600 dark:bg-slate-950"
                                    >
                                        {ROLES.map((r) => (
                                            <option key={r} value={r}>
                                                {r}
                                            </option>
                                        ))}
                                    </select>
                                ),
                            },
                            {
                                key: "active",
                                header: "Status",
                                render: (u) => (
                                    <Badge tone={u.is_active ? "good" : "bad"}>
                                        {u.is_active ? "active" : "deactivated"}
                                    </Badge>
                                ),
                            },
                            {
                                key: "created",
                                header: "Joined",
                                render: (u) => formatDate(u.created_at),
                            },
                            {
                                key: "act",
                                header: "Access",
                                render: (u) =>
                                    String(u.id) === me ? (
                                        <span className="text-sm text-slate-600 dark:text-slate-400">
                                            You
                                        </span>
                                    ) : (
                                        <Button
                                            variant={u.is_active ? "secondary" : "primary"}
                                            aria-label={`${u.is_active ? "Deactivate" : "Reactivate"} ${u.email}`}
                                            disabled={update.isPending}
                                            onClick={() =>
                                                (u.is_active
                                                    ? window.confirm(
                                                          `Deactivate ${u.email}? They are signed out at once.`,
                                                      )
                                                    : true) &&
                                                update.mutate({
                                                    id: String(u.id),
                                                    body: { is_active: !u.is_active },
                                                })
                                            }
                                        >
                                            {u.is_active ? "Deactivate" : "Reactivate"}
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
