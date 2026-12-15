import { PIPELINE, type NodeState } from "@/components/research/pipeline";

const ICON: Record<NodeState["status"], string> = {
    pending: "○",
    running: "◐",
    completed: "●",
    failed: "✕",
};
const COLOR: Record<NodeState["status"], string> = {
    pending: "text-slate-400",
    running: "text-sky-600 animate-pulse",
    completed: "text-emerald-600",
    failed: "text-red-600",
};

export function AgentPipeline({ nodes }: { nodes: Record<string, NodeState> }) {
    return (
        <ol className="flex flex-col gap-1" aria-label="Agent pipeline">
            {PIPELINE.map(({ node, label, optional }) => {
                const state = nodes[node];
                if (!state || (optional && state.status === "pending")) return null;
                return (
                    <li
                        key={node}
                        data-node={node}
                        data-status={state.status}
                        className="flex items-center gap-2 text-sm"
                    >
                        <span aria-hidden className={`w-4 text-center ${COLOR[state.status]}`}>
                            {ICON[state.status]}
                        </span>
                        <span>{label}</span>
                        <span className="sr-only">: {state.status}</span>
                        {state.started > 1 && (
                            <span className="text-xs text-slate-600 dark:text-slate-400">
                                {state.completed}/{state.started}
                            </span>
                        )}
                    </li>
                );
            })}
        </ol>
    );
}
