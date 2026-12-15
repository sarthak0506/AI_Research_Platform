import { Badge, type Tone } from "@/components/ui";

const TONE: Record<string, Tone> = { High: "good", Medium: "info", Low: "warn", Unverified: "bad" };

/** The label the verifier gave a claim. A claim with no supporting verdict shows "Unverified". */
export function ConfidenceBadge({ label }: { label: string | null | undefined }) {
    const text = label ?? "Unverified";
    return (
        <span className="ml-1 align-middle">
            <Badge tone={TONE[text] ?? "neutral"}>{text}</Badge>
        </span>
    );
}
