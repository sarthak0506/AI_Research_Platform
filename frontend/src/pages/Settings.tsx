import { useState } from "react";

import { ThemeToggle } from "@/components/layout/AppShell";
import { Button, Card, ErrorNote, formatDate } from "@/components/ui";
import { download } from "@/lib/download";
import { useAuth } from "@/services/auth";

export function Settings() {
    const { state } = useAuth();
    const [error, setError] = useState<unknown>(null);
    const [busy, setBusy] = useState(false);
    if (state.status !== "signed_in") return null;
    const user = state.user;

    async function exportData() {
        setBusy(true);
        setError(null);
        try {
            await download("/users/me/export", "my-researchos-data.json");
        } catch (e) {
            setError(e);
        } finally {
            setBusy(false);
        }
    }

    return (
        <div className="flex flex-col gap-4">
            <h1 className="text-2xl font-semibold">Settings</h1>
            <Card title="Profile">
                <dl className="grid gap-2 text-sm sm:grid-cols-2">
                    <div>
                        <dt className="text-slate-600 dark:text-slate-400">Email</dt>
                        <dd>{user.email}</dd>
                    </div>
                    <div>
                        <dt className="text-slate-600 dark:text-slate-400">Name</dt>
                        <dd>{user.display_name || "—"}</dd>
                    </div>
                    <div>
                        <dt className="text-slate-600 dark:text-slate-400">Role</dt>
                        <dd>{user.role}</dd>
                    </div>
                    <div>
                        <dt className="text-slate-600 dark:text-slate-400">Member since</dt>
                        <dd>{formatDate(user.created_at)}</dd>
                    </div>
                </dl>
            </Card>
            <Card title="Appearance">
                <ThemeToggle />
            </Card>
            <Card title="Your data">
                <p className="mb-3 text-sm text-slate-700 dark:text-slate-300">
                    Download everything stored about you as one JSON file: your runs, reports,
                    scores, cached reports and recent topics.
                </p>
                <ErrorNote error={error} />
                <Button variant="secondary" onClick={() => void exportData()} disabled={busy}>
                    {busy ? "Preparing…" : "Download my data"}
                </Button>
            </Card>
        </div>
    );
}
