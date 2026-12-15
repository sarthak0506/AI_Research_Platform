import type { ReactNode } from "react";
import { Navigate, useLocation, type RouteObject } from "react-router";

import { AppShell } from "@/components/layout/AppShell";
import { Spinner } from "@/components/ui";
import { History } from "@/pages/History";
import { Login } from "@/pages/Login";
import { Memory } from "@/pages/Memory";
import { NewResearch } from "@/pages/NewResearch";
import { Register } from "@/pages/Register";
import { ReportView } from "@/pages/ReportView";
import { RunView } from "@/pages/RunView";
import { Settings } from "@/pages/Settings";
import { useAuth } from "@/services/auth";

/** Signed-in users only; anonymous visitors go to /login and come back afterwards. */
export function RequireAuth({ children, role }: { children: ReactNode; role?: string }) {
    const { state } = useAuth();
    const location = useLocation();
    if (state.status === "loading") return <Spinner label="Restoring your session" />;
    if (state.status === "anonymous")
        return <Navigate to="/login" replace state={{ from: location.pathname }} />;
    if (role && state.user.role !== role) return <Navigate to="/app/research/new" replace />;
    return <>{children}</>;
}

export const routes: RouteObject[] = [
    { path: "/", element: <Navigate to="/app/research/new" replace /> },
    { path: "/login", element: <Login /> },
    { path: "/register", element: <Register /> },
    {
        path: "/app",
        element: (
            <RequireAuth>
                <AppShell />
            </RequireAuth>
        ),
        children: [
            { index: true, element: <Navigate to="research/new" replace /> },
            { path: "research/new", element: <NewResearch /> },
            { path: "research/:runId", element: <RunView /> },
            { path: "research/:runId/report", element: <ReportView /> },
            { path: "history", element: <History /> },
            { path: "memory", element: <Memory /> },
            { path: "settings", element: <Settings /> },
        ],
    },
    {
        // The admin area arrives in Phase 9; until then only the role check exists.
        path: "/admin/*",
        element: (
            <RequireAuth role="admin">
                <Navigate to="/app/research/new" replace />
            </RequireAuth>
        ),
    },
    { path: "*", element: <Navigate to="/" replace /> },
];
