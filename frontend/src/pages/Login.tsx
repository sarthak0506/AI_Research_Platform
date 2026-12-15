import { useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";

import { ThemeToggle } from "@/components/layout/AppShell";
import { Button, Card, ErrorNote, Field } from "@/components/ui";
import { useAuth } from "@/services/auth";

export function AuthPage({ title, children }: { title: string; children: ReactNode }) {
    return (
        <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-4 p-6">
            <div className="flex items-center justify-between">
                <p className="text-lg font-semibold">ResearchOS</p>
                <ThemeToggle />
            </div>
            <Card>
                <h1 className="mb-4 text-xl font-semibold">{title}</h1>
                {children}
            </Card>
        </main>
    );
}

export function Login() {
    const { state, login } = useAuth();
    const navigate = useNavigate();
    const location = useLocation();
    const from = (location.state as { from?: string } | null)?.from ?? "/app/research/new";
    const [error, setError] = useState<unknown>(null);
    const [busy, setBusy] = useState(false);

    if (state.status === "signed_in") return <Navigate to={from} replace />;

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setBusy(true);
        setError(null);
        try {
            await login(String(form.get("email")), String(form.get("password")));
            navigate(from, { replace: true });
        } catch (e) {
            setError(e);
        } finally {
            setBusy(false);
        }
    }

    return (
        <AuthPage title="Sign in">
            <form onSubmit={submit} className="flex flex-col gap-3">
                <Field label="Email" name="email" type="email" autoComplete="username" required />
                <Field
                    label="Password"
                    name="password"
                    type="password"
                    autoComplete="current-password"
                    required
                />
                <ErrorNote error={error} />
                <Button type="submit" disabled={busy}>
                    {busy ? "Signing in…" : "Sign in"}
                </Button>
            </form>
            <p className="mt-4 text-sm">
                No account?{" "}
                <Link className="text-sky-700 underline dark:text-sky-400" to="/register">
                    Create one
                </Link>
            </p>
        </AuthPage>
    );
}
