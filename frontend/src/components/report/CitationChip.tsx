import { useEffect, useId, useRef, useState } from "react";

import { safeHref } from "@/lib/safe";

export interface CitedEvidence {
    quote: string;
    source: {
        number: number | null;
        title: string | null;
        publisher: string | null;
        domain: string;
        url: string;
        published_at: string | null;
    };
}

/** "[n]" that opens the quotes and source behind it. Escape or a click outside closes it. */
export function CitationChip({
    number,
    evidence,
    confidence,
}: {
    number: number;
    evidence: CitedEvidence[];
    confidence?: string | null;
}) {
    const [open, setOpen] = useState(false);
    const id = useId();
    const root = useRef<HTMLSpanElement>(null);
    const source = evidence[0]?.source;

    useEffect(() => {
        if (!open) return;
        const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
        const onClick = (e: MouseEvent) => {
            if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
        };
        document.addEventListener("keydown", onKey);
        document.addEventListener("mousedown", onClick);
        return () => {
            document.removeEventListener("keydown", onKey);
            document.removeEventListener("mousedown", onClick);
        };
    }, [open]);

    return (
        <span ref={root} className="relative inline-block">
            <button
                type="button"
                aria-expanded={open}
                aria-controls={id}
                aria-label={`Source ${number}`}
                onClick={() => setOpen(!open)}
                className="mx-0.5 rounded px-1 text-xs font-medium text-sky-700 hover:bg-sky-100 dark:text-sky-300 dark:hover:bg-sky-900"
            >
                [{number}]
            </button>
            {open && (
                <span
                    id={id}
                    role="dialog"
                    aria-label={`Source ${number}`}
                    className="absolute left-0 top-6 z-20 block w-80 rounded-md border border-slate-200 bg-white p-3 text-left text-sm shadow-lg dark:border-slate-700 dark:bg-slate-900"
                >
                    {source && (
                        <span className="mb-2 block">
                            {safeHref(source.url) ? (
                                <a
                                    href={safeHref(source.url)}
                                    target="_blank"
                                    rel="noopener noreferrer nofollow"
                                    className="font-medium text-sky-700 underline dark:text-sky-400"
                                >
                                    {source.title || source.domain}
                                </a>
                            ) : (
                                <span className="font-medium">{source.title || source.domain}</span>
                            )}
                            <span className="block text-xs text-slate-600 dark:text-slate-400">
                                {source.publisher || source.domain}
                                {source.published_at ? ` · ${source.published_at}` : ""}
                            </span>
                        </span>
                    )}
                    {evidence.map((e, i) => (
                        <blockquote
                            key={i}
                            className="mb-1 border-l-2 border-slate-300 pl-2 text-xs italic dark:border-slate-600"
                        >
                            “{e.quote}”
                        </blockquote>
                    ))}
                    {confidence && (
                        <span className="mt-1 block text-xs">Claim confidence: {confidence}</span>
                    )}
                </span>
            )}
        </span>
    );
}
