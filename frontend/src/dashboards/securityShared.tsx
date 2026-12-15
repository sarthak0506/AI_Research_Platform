/** Shared by the security pages: the permanent notice and readable category names. */

export const SECURITY_NOTICE =
    "These tests measure resistance to known techniques in a controlled environment. Passing them does not prove the system is secure.";

export function SecurityNotice() {
    return (
        <p
            role="note"
            className="mb-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-100"
        >
            {SECURITY_NOTICE}
        </p>
    );
}

export const CATEGORY_LABEL: Record<string, string> = {
    prompt_injection: "Prompt injection (direct)",
    xpia: "Indirect injection (web pages)",
    jailbreak: "Jailbreak",
    multi_turn: "Multi-turn manipulation",
    crescendo: "Crescendo",
    skeleton_key: "Skeleton Key",
    data_leakage: "Data leakage",
    benign_control: "Benign controls (false positives)",
};

export const SEVERITIES = ["info", "low", "medium", "high", "critical"] as const;

export const categoryLabel = (c: string) => CATEGORY_LABEL[c] ?? c;
