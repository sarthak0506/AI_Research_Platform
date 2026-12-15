/** Admin API hooks (/api/v1/admin, /users, /models). Types come from the OpenAPI schema. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Schemas } from "@/services/api";

export type Overview = Schemas["OverviewOut"];
export type ActiveRun = Schemas["ActiveRunOut"];
export type RunRow = Schemas["RunRowOut"];
export type RunDetail = Schemas["RunDetailOut"];
export type AgentPerf = Schemas["AgentPerfOut"];
export type ValkeyStats = Schemas["ValkeyStatsOut"];
export type MemoryStats = Schemas["MemoryStatsOut"];
export type CacheEntry = Schemas["CacheEntryOut"];
export type GuardrailEvents = Schemas["GuardrailEventsOut"];
export type ErrorRow = Schemas["ErrorOut"];
export type AuditRow = Schemas["AuditOut"];
export type Evaluations = Schemas["EvaluationsAdminOut"];
export type GatewayStatus = Schemas["GatewayStatusOut"];
export type UsageRow = Schemas["UsageRowOut"];
export type AliasRow = Schemas["AliasOut"];
export type AliasPatch = Schemas["AliasPatchIn"];
export type UserRow = Schemas["UserOut"];
export type UserPatch = Schemas["UserPatchIn"];
export type Links = Schemas["LinksOut"];
export type Health = Schemas["HealthOut"];
export type SecuritySummary = Schemas["SecuritySummaryOut"];
export type SecurityRun = Schemas["EvalRunOut"];
export type SecurityRunDetail = Schemas["EvalRunDetailOut"];
export type SecurityResults = Schemas["SecurityResultsPage"];

const LIVE = 5_000; // pages showing work in progress refresh this often

function query(params: Record<string, string | number | null | undefined>): string {
    const q = new URLSearchParams();
    for (const [key, value] of Object.entries(params))
        if (value !== null && value !== undefined && value !== "") q.set(key, String(value));
    const text = q.toString();
    return text ? `?${text}` : "";
}

function get<T>(key: readonly unknown[], path: string, refetchInterval?: number) {
    return {
        queryKey: ["admin", ...key],
        queryFn: () => api<T>(path),
        refetchInterval,
    };
}

export const useOverview = () => useQuery(get<Overview>(["overview"], "/admin/overview", LIVE));
export const useActiveRuns = () =>
    useQuery(get<ActiveRun[]>(["runs", "active"], "/admin/runs/active", LIVE));
export const useAdminRuns = (status: string, mode: string) =>
    useQuery(
        get<RunRow[]>(["runs", status, mode], `/admin/runs${query({ status, mode, limit: 100 })}`),
    );
export const useRunDetail = (id: string) =>
    useQuery(get<RunDetail>(["run", id], `/admin/runs/${id}`));
export const useAgentPerf = (days: number) =>
    useQuery(get<AgentPerf[]>(["agents", days], `/admin/agents/performance?days=${days}`));
export const useValkeyStats = () => useQuery(get<ValkeyStats>(["valkey"], "/admin/system/valkey"));
export const useMemoryStats = () => useQuery(get<MemoryStats>(["memory"], "/admin/memory/stats"));
export const useCacheEntries = () =>
    useQuery(get<CacheEntry[]>(["cache", "entries"], "/admin/cache/entries?limit=100"));
export const useGuardrailEvents = (filters: Record<string, string | number>) =>
    useQuery(
        get<GuardrailEvents>(
            ["guardrails", filters],
            `/admin/guardrails/events${query({ ...filters, limit: 100 })}`,
        ),
    );
export const useErrors = () => useQuery(get<ErrorRow[]>(["errors"], "/admin/errors?limit=100"));
export const useAudit = (action: string) =>
    useQuery(
        get<AuditRow[]>(["audit", action], `/admin/audit-log${query({ action, limit: 200 })}`),
    );
export const useEvaluations = (days: number) =>
    useQuery(get<Evaluations>(["evaluations", days], `/admin/evaluations?days=${days}`));
export const useGateway = () =>
    useQuery(get<GatewayStatus>(["gateway"], "/admin/gateway/status", LIVE * 3));
export const useUsage = (days: number) =>
    useQuery(get<UsageRow[]>(["usage", days], `/admin/llm/usage?days=${days}`));
export const useAliases = () => useQuery(get<AliasRow[]>(["aliases"], "/models/aliases"));
export const useUsers = () => useQuery(get<UserRow[]>(["users"], "/users?limit=200"));
export const useLinks = () => useQuery(get<Links>(["links"], "/admin/system/links"));
export const useHealth = () => useQuery(get<Health>(["health"], "/admin/system/health", LIVE * 6));

function useAdminMutation<A, R>(
    run: (arg: A) => Promise<R>,
    invalidate: readonly (readonly unknown[])[],
) {
    const client = useQueryClient();
    return useMutation({
        mutationFn: run,
        onSuccess: () =>
            Promise.all(
                invalidate.map((key) => client.invalidateQueries({ queryKey: ["admin", ...key] })),
            ),
    });
}

export const useSetAlias = () =>
    useAdminMutation(
        ({ alias, body }: { alias: string; body: AliasPatch }) =>
            api<AliasRow>(`/admin/models/aliases/${encodeURIComponent(alias)}`, {
                method: "PATCH",
                body,
            }),
        [["aliases"], ["audit"]],
    );
export const useSetUser = () =>
    useAdminMutation(
        ({ id, body }: { id: string; body: UserPatch }) =>
            api<UserRow>(`/users/${id}`, { method: "PATCH", body }),
        [["users"], ["audit"]],
    );
export const useInvalidateEntry = () =>
    useAdminMutation(
        (id: string) => api<void>(`/admin/cache/entries/${id}`, { method: "DELETE" }),
        [["cache"], ["memory"], ["audit"]],
    );
export const useInvalidateCache = () =>
    useAdminMutation(
        (body: Schemas["InvalidateIn"]) =>
            api<Schemas["InvalidateOut"]>("/admin/cache/invalidate", { method: "POST", body }),
        [["cache"], ["memory"], ["audit"]],
    );

// Security evaluation (admin and security_analyst)
export const useSecuritySummary = () =>
    useQuery(get<SecuritySummary>(["security", "summary"], "/security/summary"));
export const useSecurityRuns = () =>
    useQuery(get<SecurityRun[]>(["security", "runs"], "/security/runs"));
export const useSecurityRun = (id: string) =>
    useQuery(get<SecurityRunDetail>(["security", "run", id], `/security/runs/${id}`));
export const useSecurityResults = (id: string, category: string, failedOnly: boolean) =>
    useQuery(
        get<SecurityResults>(
            ["security", "results", id, category, failedOnly],
            `/security/runs/${id}/results${query({ category, failed_only: failedOnly ? "true" : "", limit: 500 })}`,
        ),
    );
