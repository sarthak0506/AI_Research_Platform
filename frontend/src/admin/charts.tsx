/** Recharts wrappers for the admin pages. One series per chart, in one validated blue
 * (#257de0 light / #338ced dark: lightness band, chroma and 3:1 contrast pass on white and on
 * slate-900, checked with the data-viz palette validator). Text uses text colours, never the
 * series colour. Every chart has a table view, so no value depends on hovering. */
import type { ReactNode } from "react";
import {
    Bar,
    BarChart,
    CartesianGrid,
    LabelList,
    Line,
    LineChart,
    ResponsiveContainer,
    Tooltip,
    XAxis,
    YAxis,
} from "recharts";

import { DataTable, formatNumber } from "@/admin/components";
import { useTheme } from "@/app/theme";

const PALETTE = {
    light: {
        series: "#257de0",
        grid: "#e2e8f0",
        axis: "#cbd5e1",
        text: "#475569",
        ink: "#0f172a",
        surface: "#ffffff",
    },
    dark: {
        series: "#338ced",
        grid: "#1e293b",
        axis: "#334155",
        text: "#94a3b8",
        ink: "#f1f5f9",
        surface: "#0f172a",
    },
} as const;

export interface Point {
    label: string;
    value: number;
}

function usePalette() {
    return PALETTE[useTheme() === "dark" ? "dark" : "light"];
}

function ChartTooltip({
    active,
    payload,
    label,
    format,
    valueLabel,
}: {
    active?: boolean;
    payload?: { value?: number | string }[];
    label?: string | number;
    format: (v: number) => string;
    valueLabel: string;
}) {
    if (!active || !payload?.length) return null;
    const value = Number(payload[0]?.value ?? 0);
    return (
        <div className="rounded-md border border-slate-200 bg-white px-3 py-2 text-sm shadow dark:border-slate-700 dark:bg-slate-900">
            <p className="font-semibold">{format(value)}</p>
            <p className="text-slate-600 dark:text-slate-400">
                {valueLabel} · {String(label ?? "")}
            </p>
        </div>
    );
}

function TableView({
    title,
    data,
    format,
    labelHeader,
    valueLabel,
}: {
    title: string;
    data: Point[];
    format: (v: number) => string;
    labelHeader: string;
    valueLabel: string;
}) {
    return (
        <details className="mt-2">
            <summary className="cursor-pointer text-sm text-slate-700 dark:text-slate-300">
                Table view
            </summary>
            <DataTable
                caption={title}
                rows={data}
                rowKey={(p) => p.label}
                columns={[
                    { key: "label", header: labelHeader, render: (p) => p.label },
                    {
                        key: "value",
                        header: valueLabel,
                        render: (p) => format(p.value),
                        numeric: true,
                    },
                ]}
            />
        </details>
    );
}

function Figure({ title, children }: { title: string; children: ReactNode }) {
    return (
        <figure>
            <figcaption className="sr-only">{title}</figcaption>
            {children}
        </figure>
    );
}

/** Horizontal bars for named categories (value at the bar tip), or columns for an ordered
 * axis such as a histogram (values in the tooltip and the table view). */
export function BarChartView({
    title,
    data,
    valueLabel,
    labelHeader = "Category",
    format = formatNumber,
    columns = false,
}: {
    title: string;
    data: Point[];
    valueLabel: string;
    labelHeader?: string;
    format?: (v: number) => string;
    columns?: boolean;
}) {
    const c = usePalette();
    if (data.length === 0)
        return <p className="text-sm text-slate-600 dark:text-slate-400">No data yet.</p>;
    const tick = { fill: c.text, fontSize: 12 };
    const tooltip = (
        <Tooltip
            cursor={{ fill: c.grid, fillOpacity: 0.5 }}
            content={<ChartTooltip format={format} valueLabel={valueLabel} />}
        />
    );
    const height = columns ? 240 : Math.max(120, data.length * 36 + 40);
    return (
        <Figure title={title}>
            <ResponsiveContainer width="100%" height={height}>
                {columns ? (
                    <BarChart data={data} margin={{ top: 8, right: 8, bottom: 4, left: 0 }}>
                        <CartesianGrid vertical={false} stroke={c.grid} />
                        <XAxis dataKey="label" tick={tick} stroke={c.axis} tickLine={false} />
                        <YAxis
                            tick={tick}
                            stroke={c.axis}
                            tickLine={false}
                            axisLine={false}
                            tickFormatter={(v: number) => formatNumber(v)}
                            width={48}
                            allowDecimals={false}
                            domain={[0, "dataMax"]}
                        />
                        {tooltip}
                        <Bar
                            dataKey="value"
                            name={valueLabel}
                            fill={c.series}
                            maxBarSize={24}
                            radius={[4, 4, 0, 0]}
                            isAnimationActive={false}
                        />
                    </BarChart>
                ) : (
                    <BarChart
                        data={data}
                        layout="vertical"
                        margin={{ top: 4, right: 56, bottom: 4, left: 8 }}
                    >
                        <CartesianGrid horizontal={false} stroke={c.grid} />
                        <XAxis
                            type="number"
                            tick={tick}
                            stroke={c.axis}
                            tickLine={false}
                            tickFormatter={(v: number) => formatNumber(v)}
                            allowDecimals={false}
                            domain={[0, "dataMax"]}
                        />
                        <YAxis
                            type="category"
                            dataKey="label"
                            tick={tick}
                            stroke={c.axis}
                            tickLine={false}
                            width={labelWidth(data)}
                        />
                        {tooltip}
                        <Bar
                            dataKey="value"
                            name={valueLabel}
                            fill={c.series}
                            maxBarSize={24}
                            radius={[0, 4, 4, 0]}
                            isAnimationActive={false}
                        >
                            <LabelList
                                dataKey="value"
                                position="right"
                                fill={c.ink}
                                fontSize={12}
                                formatter={(v: unknown) => format(Number(v))}
                            />
                        </Bar>
                    </BarChart>
                )}
            </ResponsiveContainer>
            <TableView
                title={title}
                data={data}
                format={format}
                labelHeader={labelHeader}
                valueLabel={valueLabel}
            />
        </Figure>
    );
}

/** One line over time: 2px, end-dots with a surface ring, crosshair tooltip. */
export function LineChartView({
    title,
    data,
    valueLabel,
    labelHeader = "Day",
    format = formatNumber,
    domain,
}: {
    title: string;
    data: Point[];
    valueLabel: string;
    labelHeader?: string;
    format?: (v: number) => string;
    domain?: [number, number];
}) {
    const c = usePalette();
    if (data.length === 0)
        return <p className="text-sm text-slate-600 dark:text-slate-400">No data yet.</p>;
    const tick = { fill: c.text, fontSize: 12 };
    return (
        <Figure title={title}>
            <ResponsiveContainer width="100%" height={240}>
                <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
                    <CartesianGrid vertical={false} stroke={c.grid} />
                    <XAxis dataKey="label" tick={tick} stroke={c.axis} tickLine={false} />
                    <YAxis
                        tick={tick}
                        stroke={c.axis}
                        tickLine={false}
                        axisLine={false}
                        width={48}
                        domain={domain ?? ["auto", "auto"]}
                        tickFormatter={(v: number) => formatNumber(v)}
                    />
                    <Tooltip
                        cursor={{ stroke: c.axis, strokeWidth: 1 }}
                        content={<ChartTooltip format={format} valueLabel={valueLabel} />}
                    />
                    <Line
                        type="monotone"
                        dataKey="value"
                        name={valueLabel}
                        stroke={c.series}
                        strokeWidth={2}
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        dot={{ r: 4, fill: c.series, stroke: c.surface, strokeWidth: 2 }}
                        activeDot={{ r: 5, fill: c.series, stroke: c.surface, strokeWidth: 2 }}
                        isAnimationActive={false}
                    >
                        <LabelList
                            dataKey="value"
                            content={(props) => {
                                const { x, y, index, value } = props as {
                                    x?: number;
                                    y?: number;
                                    index?: number;
                                    value?: number;
                                };
                                if (index !== data.length - 1 || x === undefined || y === undefined)
                                    return null;
                                return (
                                    <text
                                        x={x}
                                        y={y - 12}
                                        textAnchor="middle"
                                        fill={c.ink}
                                        fontSize={12}
                                    >
                                        {format(Number(value))}
                                    </text>
                                );
                            }}
                        />
                    </Line>
                </LineChart>
            </ResponsiveContainer>
            <TableView
                title={title}
                data={data}
                format={format}
                labelHeader={labelHeader}
                valueLabel={valueLabel}
            />
        </Figure>
    );
}

/** Room for the longest category name at 12px (about 7px a character), within limits. */
function labelWidth(data: Point[]): number {
    const longest = Math.max(...data.map((p) => p.label.length));
    return Math.min(220, Math.max(60, longest * 7 + 16));
}

/** {key: count} -> chart points, largest first. */
export function toPoints(counts: Record<string, number> | undefined, sort = true): Point[] {
    const points = Object.entries(counts ?? {}).map(([label, value]) => ({ label, value }));
    return sort ? points.sort((a, b) => b.value - a.value) : points;
}
