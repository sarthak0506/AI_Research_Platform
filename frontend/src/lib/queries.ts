/** Server data for the pages, typed from the API's OpenAPI schema (src/types/api.ts). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Schemas } from "@/services/api";

export type Run = Schemas["RunOut"];
export type Source = Schemas["SourceOut"];
export type Agent = Schemas["AgentOut"];
export type Report = Schemas["ReportOut"];
export type Claim = Schemas["ClaimOut"];
export type Evaluation = Schemas["EvaluationOut"];
export type Metric = Schemas["MetricOut"];
export type RecentQuery = Schemas["RecentQueryOut"];
export type CacheStats = Schemas["CacheStatsOut"];
export type ResearchIn = Schemas["ResearchIn"];
export type EditedSubQuestion = Schemas["EditedSubQuestion"];

export const keys = {
    runs: ["runs"] as const,
    run: (id: string) => ["run", id] as const,
    sources: (id: string) => ["run", id, "sources"] as const,
    agents: (id: string) => ["run", id, "agents"] as const,
    report: (id: string) => ["report", id] as const,
    claims: (id: string) => ["report", id, "claims"] as const,
    evaluation: (id: string) => ["report", id, "evaluation"] as const,
    recent: ["memory", "recent"] as const,
    cacheStats: ["cache", "stats"] as const,
};

export function useRuns() {
    return useQuery({ queryKey: keys.runs, queryFn: () => api<Run[]>("/research?limit=100") });
}

export function useRun(id: string) {
    return useQuery({ queryKey: keys.run(id), queryFn: () => api<Run>(`/research/${id}`) });
}

export function useSources(id: string) {
    return useQuery({
        queryKey: keys.sources(id),
        queryFn: () => api<Source[]>(`/research/${id}/sources`),
    });
}

export function useAgents(id: string) {
    return useQuery({
        queryKey: keys.agents(id),
        queryFn: () => api<Agent[]>(`/research/${id}/agents`),
    });
}

export function useReport(id: string) {
    return useQuery({
        queryKey: keys.report(id),
        queryFn: () => api<Report>(`/reports/${id}`),
        retry: false,
    });
}

export function useClaims(id: string) {
    return useQuery({
        queryKey: keys.claims(id),
        queryFn: () => api<Claim[]>(`/reports/${id}/claims`),
        retry: false,
    });
}

export function useEvaluation(id: string) {
    return useQuery({
        queryKey: keys.evaluation(id),
        queryFn: () => api<Evaluation>(`/reports/${id}/evaluation`),
        retry: false,
    });
}

export function useRecentQueries() {
    return useQuery({
        queryKey: keys.recent,
        queryFn: () => api<RecentQuery[]>("/memory/recent-queries"),
    });
}

export function useCacheStats() {
    return useQuery({ queryKey: keys.cacheStats, queryFn: () => api<CacheStats>("/cache/stats") });
}

export function useStartResearch() {
    const client = useQueryClient();
    return useMutation({
        // One key per form submission: a double click or a retry creates one run, not two.
        mutationFn: ({ body, idempotencyKey }: { body: ResearchIn; idempotencyKey: string }) =>
            api<Schemas["ResearchCreated"]>("/research", {
                method: "POST",
                body,
                headers: { "Idempotency-Key": idempotencyKey },
            }),
        onSuccess: async () => {
            // the new run is in the history and is now the most recent topic
            await Promise.all([
                client.invalidateQueries({ queryKey: keys.runs }),
                client.invalidateQueries({ queryKey: keys.recent }),
            ]);
        },
    });
}

export function useRunAction(id: string) {
    const client = useQueryClient();
    const refresh = () => client.invalidateQueries({ queryKey: keys.run(id) });
    return {
        cancel: useMutation({
            mutationFn: () => api<Run>(`/research/${id}/cancel`, { method: "POST" }),
            onSuccess: refresh,
        }),
        resume: useMutation({
            mutationFn: (body: Schemas["ResumeIn"] | undefined) =>
                api<Run>(`/research/${id}/resume`, { method: "POST", body }),
            onSuccess: refresh,
        }),
    };
}

export function useDeleteRun() {
    const client = useQueryClient();
    return useMutation({
        mutationFn: (id: string) => api<void>(`/research/${id}`, { method: "DELETE" }),
        onSuccess: () => client.invalidateQueries({ queryKey: keys.runs }),
    });
}

export function useForgetMemory() {
    const client = useQueryClient();
    return useMutation({
        mutationFn: () => api<Schemas["ForgetOut"]>("/memory", { method: "DELETE" }),
        onSuccess: () => {
            void client.invalidateQueries({ queryKey: keys.recent });
            void client.invalidateQueries({ queryKey: keys.cacheStats });
        },
    });
}
