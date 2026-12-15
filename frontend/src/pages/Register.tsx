import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { Button, ErrorNote, Field } from "@/components/ui";
import { AuthPage } from "@/pages/Login";
import { useAuth } from "@/services/auth";

export function Register() {
    const { register } = useAuth();
    const navigate = useNavigate();
    const [error, setError] = useState<unknown>(null);
    const [busy, setBusy] = useState(false);

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setBusy(true);
        setError(null);
        try {
            await register(
                String(form.get("email")),
                String(form.get("password")),
                String(form.get("display_name") ?? ""),
            );
            navigate("/app/research/new", { replace: true });
        } catch (e) {
            setError(e);
        } finally {
            setBusy(false);
        }
    }

    return (
        <AuthPage title="Create an account">
            <form onSubmit={submit} className="flex flex-col gap-3">
                <Field label="Email" name="email" type="email" autoComplete="email" required />
                <Field
                    label="Name (optional)"
                    name="display_name"
                    maxLength={120}
                    autoComplete="name"
                />
                <Field
                    label="Password"
                    name="password"
                    type="password"
                    autoComplete="new-password"
                    minLength={12}
                    maxLength={128}
                    hint="At least 12 characters."
                    required
                />
                <ErrorNote error={error} />
                <Button type="submit" disabled={busy}>
                    {busy ? "Creating…" : "Create account"}
                </Button>
            </form>
            <p className="mt-4 text-sm">
                Have an account?{" "}
                <Link className="text-sky-700 underline dark:text-sky-400" to="/login">
                    Sign in
                </Link>
            </p>
        </AuthPage>
    );
}
