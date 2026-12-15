/** Session state (plan T8.2): restored on load through the refresh cookie, ended on logout or a
 * failed refresh. */
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { z } from "zod";

import { api, apiParsed, onTokenChange, refreshAccessToken, setAccessToken } from "@/services/api";

export const UserSchema = z.object({
    id: z.string(),
    email: z.string(),
    display_name: z.string(),
    role: z.string(),
    is_active: z.boolean(),
    created_at: z.string(),
});
export type User = z.infer<typeof UserSchema>;

const TokenSchema = z.object({ access_token: z.string().min(1), expires_in: z.number() });

type AuthState =
    | { status: "loading"; user: null }
    | { status: "anonymous"; user: null }
    | { status: "signed_in"; user: User };

interface AuthContextValue {
    state: AuthState;
    login: (email: string, password: string) => Promise<void>;
    register: (email: string, password: string, displayName: string) => Promise<void>;
    logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
    const [state, setState] = useState<AuthState>({ status: "loading", user: null });

    const loadUser = useCallback(async () => {
        const user = await apiParsed("/auth/me", UserSchema);
        setState({ status: "signed_in", user });
    }, []);

    useEffect(() => {
        let live = true;
        void (async () => {
            const restored = await refreshAccessToken();
            if (!live) return;
            if (!restored) {
                setState({ status: "anonymous", user: null });
                return;
            }
            try {
                await loadUser();
            } catch {
                if (live) setState({ status: "anonymous", user: null });
            }
        })();
        const stop = onTokenChange((token) => {
            if (token === null) setState({ status: "anonymous", user: null });
        });
        return () => {
            live = false;
            stop();
        };
    }, [loadUser]);

    const login = useCallback(
        async (email: string, password: string) => {
            const token = await apiParsed("/auth/login", TokenSchema, {
                method: "POST",
                body: { email, password },
            });
            setAccessToken(token.access_token);
            await loadUser();
        },
        [loadUser],
    );

    const register = useCallback(
        async (email: string, password: string, displayName: string) => {
            await api("/auth/register", {
                method: "POST",
                body: { email, password, display_name: displayName },
            });
            await login(email, password);
        },
        [login],
    );

    const logout = useCallback(async () => {
        try {
            await api("/auth/logout", { method: "POST" });
        } finally {
            setAccessToken(null);
        }
    }, []);

    const value = useMemo(
        () => ({ state, login, register, logout }),
        [state, login, register, logout],
    );
    return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
    const value = useContext(AuthContext);
    if (!value) throw new Error("useAuth outside AuthProvider");
    return value;
}
