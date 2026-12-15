/**
 * The report, rendered from its structured form: each claim's text, its citation chips and its
 * confidence. Text is rendered as text (React escapes it); no Markdown or HTML from the report is
 * ever interpreted, so markup in source-derived text cannot become page content.
 */
import { CitationChip, type CitedEvidence } from "@/components/report/CitationChip";
import { ConfidenceBadge } from "@/components/report/ConfidenceBadge";
import type { Claim } from "@/lib/queries";

interface StructuredClaim {
    kind?: string;
    text: string;
    claim_id?: string;
    finding_ids?: string[];
    badge?: string;
}
interface Block {
    type: string;
    claims?: StructuredClaim[];
    caption?: string;
    columns?: string[];
    rows?: string[][];
    finding_ids?: string[];
}
export interface Section {
    key: string;
    heading: string;
    blocks: Block[];
}

function chips(evidence: CitedEvidence[], confidence?: string | null) {
    const byNumber = new Map<number, CitedEvidence[]>();
    for (const e of evidence) {
        if (e.source.number === null) continue;
        byNumber.set(e.source.number, [...(byNumber.get(e.source.number) ?? []), e]);
    }
    return [...byNumber.entries()]
        .sort(([a], [b]) => a - b)
        .map(([n, items]) => (
            <CitationChip key={n} number={n} evidence={items} confidence={confidence} />
        ));
}

export function ReportBody({ sections, claims }: { sections: Section[]; claims: Claim[] }) {
    const byId = new Map(claims.map((c) => [c.id, c]));
    const byFinding = new Map<string, CitedEvidence>();
    for (const c of claims) for (const e of c.evidence) byFinding.set(e.finding_id, e);

    return (
        <article className="flex flex-col gap-6">
            {sections
                .filter((s) => s.key !== "references")
                .map((section) => (
                    <section
                        key={section.key}
                        id={`section-${section.key}`}
                        aria-labelledby={`h-${section.key}`}
                    >
                        <h2 id={`h-${section.key}`} className="mb-2 text-xl font-semibold">
                            {section.heading}
                        </h2>
                        {section.blocks.map((block, i) =>
                            block.type === "paragraph" ? (
                                <p key={i} className="mb-3 leading-relaxed">
                                    {(block.claims ?? []).map((sc, j) => {
                                        const claim = sc.claim_id
                                            ? byId.get(sc.claim_id)
                                            : undefined;
                                        const factual = sc.kind !== "connective";
                                        return (
                                            <span key={j} data-claim={sc.claim_id}>
                                                {sc.text}
                                                {claim &&
                                                    chips(claim.evidence, claim.confidence_label)}
                                                {factual && (sc.badge || claim) && (
                                                    <ConfidenceBadge
                                                        label={sc.badge ?? claim?.confidence_label}
                                                    />
                                                )}{" "}
                                            </span>
                                        );
                                    })}
                                </p>
                            ) : block.type === "table" ? (
                                <figure key={i} className="mb-3 overflow-x-auto">
                                    {block.caption && (
                                        <figcaption className="mb-1 text-sm italic">
                                            {block.caption}
                                            {chips(
                                                (block.finding_ids ?? []).flatMap(
                                                    (f) => byFinding.get(f) ?? [],
                                                ),
                                            )}
                                        </figcaption>
                                    )}
                                    <table className="w-full border-collapse text-sm">
                                        <thead>
                                            <tr>
                                                {(block.columns ?? []).map((c, k) => (
                                                    <th
                                                        key={k}
                                                        scope="col"
                                                        className="border border-slate-300 bg-slate-50 px-2 py-1 text-left dark:border-slate-700 dark:bg-slate-800"
                                                    >
                                                        {c}
                                                    </th>
                                                ))}
                                            </tr>
                                        </thead>
                                        <tbody>
                                            {(block.rows ?? []).map((row, r) => (
                                                <tr key={r}>
                                                    {row.map((cell, k) => (
                                                        <td
                                                            key={k}
                                                            className="border border-slate-300 px-2 py-1 align-top dark:border-slate-700"
                                                        >
                                                            {cell}
                                                        </td>
                                                    ))}
                                                </tr>
                                            ))}
                                        </tbody>
                                    </table>
                                </figure>
                            ) : null,
                        )}
                    </section>
                ))}
        </article>
    );
}

/** References: the cited sources, numbered as in the text. */
export function References({ claims }: { claims: Claim[] }) {
    const sources = new Map<number, CitedEvidence["source"]>();
    for (const c of claims)
        for (const e of c.evidence)
            if (e.source.number !== null) sources.set(e.source.number, e.source);
    const list = [...sources.entries()].sort(([a], [b]) => a - b);
    return (
        <section id="section-references" aria-labelledby="h-references">
            <h2 id="h-references" className="mb-2 text-xl font-semibold">
                References
            </h2>
            {list.length === 0 ? (
                <p className="text-sm">No sources were cited.</p>
            ) : (
                <ol className="flex flex-col gap-1 text-sm">
                    {list.map(([n, s]) => (
                        <li key={n} value={n} className="ml-6 list-decimal">
                            {s.title || s.domain}. {s.publisher || s.domain}
                            {s.published_at ? `. ${s.published_at}` : ""}.{" "}
                            <span className="break-all text-slate-600 dark:text-slate-400">
                                {s.url}
                            </span>
                        </li>
                    ))}
                </ol>
            )}
        </section>
    );
}
