/** Admin building blocks: KPI tiles, an accessible data table and the page header. */
import type { ReactNode } from "react";

import { Card, ErrorNote, Spinner } from "@/components/ui";

export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
    return (
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
            <h1 className="text-2xl font-semibold">{title}</h1>
            {children && <div className="flex flex-wrap items-end gap-2">{children}</div>}
        </div>
    );
}

/** Loading and error states for one query, so every page handles both the same way. */
export function QueryState({
    isLoading,
    error,
    label,
}: {
    isLoading: boolean;
    error: unknown;
    label: string;
}) {
    if (isLoading) return <Spinner label={`Loading ${label}`} />;
    if (error) return <ErrorNote error={error} />;
    return null;
}

const COMPACT = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
const FULL = new Intl.NumberFormat();

/** 1,284 under ten thousand, then 12.9K / 4.2M. */
export function formatNumber(value: number | null | undefined): string {
    if (value === null || value === undefined) return "—";
    return Math.abs(value) < 10_000 ? FULL.format(value) : COMPACT.format(value);
}

export function formatPercent(value: number | null | undefined, digits = 0): string {
    if (value === null || value === undefined) return "—";
    return `${(value * 100).toFixed(digits)} %`;
}

export function formatUsd(value: number | null | undefined): string {
    if (value === null || value === undefined) return "—";
    return `$${value < 1 ? value.toFixed(4) : value.toFixed(2)}`;
}

export function formatMs(value: number | null | undefined): string {
    if (value === null || value === undefined) return "—";
    return value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`;
}

export function formatBytes(value: number | null | undefined): string {
    if (value === null || value === undefined) return "—";
    const units = ["B", "KB", "MB", "GB"];
    let n = value;
    let unit = 0;
    while (n >= 1024 && unit < units.length - 1) {
        n /= 1024;
        unit += 1;
    }
    return `${n.toFixed(unit ? 1 : 0)} ${units[unit]}`;
}

export function KpiTile({
    label,
    value,
    hint,
}: {
    label: string;
    value: ReactNode;
    hint?: string;
}) {
    return (
        <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-700 dark:bg-slate-900">
            <p className="text-sm text-slate-600 dark:text-slate-400">{label}</p>
            <p className="mt-1 text-2xl font-semibold">{value}</p>
            {hint && <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">{hint}</p>}
        </div>
    );
}

export function KpiGrid({ children }: { children: ReactNode }) {
    return (
        <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">{children}</div>
    );
}

export interface Column<T> {
    key: string;
    header: string;
    render: (row: T) => ReactNode;
    numeric?: boolean;
}

/** A plain table in a keyboard-scrollable region (wide tables scroll sideways on small screens). */
export function DataTable<T>({
    caption,
    columns,
    rows,
    rowKey,
    empty = "Nothing to show.",
}: {
    caption: string;
    columns: Column<T>[];
    rows: T[];
    rowKey: (row: T, index: number) => string;
    empty?: string;
}) {
    if (rows.length === 0)
        return <p className="text-sm text-slate-600 dark:text-slate-400">{empty}</p>;
    return (
        <div className="overflow-x-auto" role="region" aria-label={caption} tabIndex={0}>
            <table className="w-full border-collapse text-sm">
                <caption className="sr-only">{caption}</caption>
                <thead>
                    <tr className="border-b border-slate-200 text-left dark:border-slate-700">
                        {columns.map((c) => (
                            <th
                                key={c.key}
                                scope="col"
                                className={`px-2 py-2 font-medium text-slate-700 dark:text-slate-300 ${c.numeric ? "text-right" : ""}`}
                            >
                                {c.header}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {rows.map((row, i) => (
                        <tr
                            key={rowKey(row, i)}
                            className="border-b border-slate-100 last:border-0 dark:border-slate-800"
                        >
                            {columns.map((c) => (
                                <td
                                    key={c.key}
                                    className={`px-2 py-2 align-top ${c.numeric ? "text-right tabular-nums" : ""}`}
                                >
                                    {c.render(row)}
                                </td>
                            ))}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

export function Section({
    title,
    children,
    actions,
}: {
    title: string;
    children: ReactNode;
    actions?: ReactNode;
}) {
    return (
        <Card title={title} actions={actions} className="mb-4">
            {children}
        </Card>
    );
}

/** A labelled native select for filter rows. */
export function Select({
    label,
    value,
    options,
    onChange,
}: {
    label: string;
    value: string;
    options: { value: string; label: string }[];
    onChange: (value: string) => void;
}) {
    return (
        <label className="flex flex-col gap-1 text-sm font-medium">
            {label}
            <select
                value={value}
                onChange={(e) => onChange(e.target.value)}
                className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm font-normal dark:border-slate-600 dark:bg-slate-950"
            >
                {options.map((o) => (
                    <option key={o.value} value={o.value}>
                        {o.label}
                    </option>
                ))}
            </select>
        </label>
    );
}

export const DAY_OPTIONS = [
    { value: "7", label: "Last 7 days" },
    { value: "30", label: "Last 30 days" },
    { value: "90", label: "Last 90 days" },
];
