/** Small, accessible building blocks (Tailwind). Native elements first: real buttons, labels and
 * dialogs, so keyboard and screen-reader behaviour comes from the browser. */
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode } from "react";
import { useId } from "react";

import { ApiError } from "@/services/api";

const VARIANTS = {
    primary:
        "bg-sky-700 text-white hover:bg-sky-800 disabled:bg-slate-400 dark:bg-sky-600 dark:hover:bg-sky-500",
    secondary:
        "border border-slate-300 bg-white text-slate-900 hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:hover:bg-slate-800",
    danger: "bg-red-700 text-white hover:bg-red-800 disabled:bg-slate-400",
    ghost: "text-slate-700 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-slate-800",
} as const;

export function Button({
    variant = "primary",
    className = "",
    ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: keyof typeof VARIANTS }) {
    return (
        <button
            type="button"
            className={`inline-flex items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium transition-colors disabled:cursor-not-allowed ${VARIANTS[variant]} ${className}`}
            {...props}
        />
    );
}

export function Card({
    title,
    children,
    className = "",
    actions,
}: {
    title?: ReactNode;
    children: ReactNode;
    className?: string;
    actions?: ReactNode;
}) {
    return (
        <section
            className={`rounded-lg border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-700 dark:bg-slate-900 ${className}`}
        >
            {(title || actions) && (
                <div className="mb-3 flex items-center justify-between gap-2">
                    {title && <h2 className="text-base font-semibold">{title}</h2>}
                    {actions}
                </div>
            )}
            {children}
        </section>
    );
}

const TONES = {
    neutral: "bg-slate-100 text-slate-800 dark:bg-slate-800 dark:text-slate-200",
    good: "bg-emerald-100 text-emerald-900 dark:bg-emerald-900/60 dark:text-emerald-100",
    warn: "bg-amber-100 text-amber-900 dark:bg-amber-900/60 dark:text-amber-100",
    bad: "bg-red-100 text-red-900 dark:bg-red-900/60 dark:text-red-100",
    info: "bg-sky-100 text-sky-900 dark:bg-sky-900/60 dark:text-sky-100",
} as const;
export type Tone = keyof typeof TONES;

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
    return (
        <span
            className={`inline-flex items-center rounded px-2 py-0.5 text-xs font-medium ${TONES[tone]}`}
        >
            {children}
        </span>
    );
}

export function Field({
    label,
    hint,
    ...props
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
    const id = useId();
    return (
        <div className="flex flex-col gap-1">
            <label htmlFor={id} className="text-sm font-medium">
                {label}
            </label>
            <input
                id={id}
                aria-describedby={hint ? `${id}-hint` : undefined}
                className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-950"
                {...props}
            />
            {hint && (
                <p id={`${id}-hint`} className="text-xs text-slate-600 dark:text-slate-400">
                    {hint}
                </p>
            )}
        </div>
    );
}

export function ErrorNote({ error }: { error: unknown }) {
    if (!error) return null;
    const api = error instanceof ApiError ? error : null;
    return (
        <div
            role="alert"
            className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100"
        >
            <p className="font-medium">{api ? api.title : "Something went wrong"}</p>
            {api?.detail && <p>{api.detail}</p>}
            {!api && error instanceof Error && <p>{error.message}</p>}
            {api?.traceId && <p className="mt-1 text-xs opacity-80">Reference: {api.traceId}</p>}
        </div>
    );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
    return (
        <span
            role="status"
            className="inline-flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300"
        >
            <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-sky-600" />
            {label}
        </span>
    );
}

export function formatDate(value: string | null | undefined): string {
    if (!value) return "—";
    return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
