/**
 * Typed API client (plan T8.2).
 *
 * The access token is kept in memory only (never localStorage), so a script injected into the
 * page cannot read a stored token later. The refresh token is an httpOnly, SameSite=Strict cookie
 * scoped to /api/v1/auth: JavaScript never sees it, and other sites cannot send it. On a 401 the
 * client refreshes once and retries; if refresh fails the session ends.
 */
import type { components } from "@/types/api";

export type Schemas = components["schemas"];

export class ApiError extends Error {
    readonly status: number;
    readonly title: string;
    readonly detail: string;
    readonly traceId: string | undefined;

    constructor(status: number, title: string, detail = "", traceId?: string) {
        super(detail ? `${title}: ${detail}` : title);
        this.status = status;
        this.title = title;
        this.detail = detail;
        this.traceId = traceId;
    }
}

type TokenListener = (token: string | null) => void;

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
const listeners = new Set<TokenListener>();

export function getAccessToken(): string | null {
    return accessToken;
}

export function setAccessToken(token: string | null): void {
    accessToken = token;
    listeners.forEach((listen) => listen(token));
}

export function onTokenChange(listen: TokenListener): () => void {
    listeners.add(listen);
    return () => listeners.delete(listen);
}

const BASE = "/api/v1";

async function toApiError(response: Response): Promise<ApiError> {
    let body: { title?: unknown; detail?: unknown; trace_id?: unknown } = {};
    try {
        body = (await response.json()) as typeof body;
    } catch {
        // not JSON: keep the status text
    }
    return new ApiError(
        response.status,
        typeof body.title === "string" ? body.title : response.statusText || "Request failed",
        typeof body.detail === "string" ? body.detail : "",
        typeof body.trace_id === "string" ? body.trace_id : undefined,
    );
}

/** One refresh at a time; concurrent 401s wait for the same attempt. */
export function refreshAccessToken(): Promise<boolean> {
    refreshing ??= (async () => {
        try {
            const response = await fetch(`${BASE}/auth/refresh`, {
                method: "POST",
                credentials: "same-origin",
            });
            if (!response.ok) {
                setAccessToken(null);
                return false;
            }
            const body = (await response.json()) as Schemas["TokenOut"];
            setAccessToken(body.access_token);
            return true;
        } catch {
            setAccessToken(null);
            return false;
        } finally {
            refreshing = null;
        }
    })();
    return refreshing;
}

export interface RequestOptions {
    method?: "GET" | "POST" | "DELETE" | "PATCH" | "PUT";
    body?: unknown;
    headers?: Record<string, string>;
    signal?: AbortSignal;
}

export async function apiFetch(path: string, options: RequestOptions = {}): Promise<Response> {
    const send = () => {
        const headers: Record<string, string> = { ...options.headers };
        if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
        if (options.body !== undefined) headers["Content-Type"] = "application/json";
        return fetch(`${BASE}${path}`, {
            method: options.method ?? "GET",
            headers,
            body: options.body === undefined ? undefined : JSON.stringify(options.body),
            credentials: "same-origin",
            signal: options.signal,
        });
    };
    let response = await send();
    if (response.status === 401 && !path.startsWith("/auth/")) {
        if (await refreshAccessToken()) response = await send();
    }
    if (!response.ok) throw await toApiError(response);
    return response;
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const response = await apiFetch(path, options);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
}

/** Parse with a zod-like schema at the boundary: a payload that does not match is an error. */
export async function apiParsed<T>(
    path: string,
    schema: { parse: (value: unknown) => T },
    options: RequestOptions = {},
): Promise<T> {
    return schema.parse(await api<unknown>(path, options));
}
