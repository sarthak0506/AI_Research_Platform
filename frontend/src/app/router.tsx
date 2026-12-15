import type { ReactNode } from "react";
import { lazy, Suspense } from "react";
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

const AdminApp = lazy(() => import("@/admin/AdminApp"));

/** Signed-in users only; anonymous visitors go to /login and come back afterwards. With
 * ``roles``, anyone else goes to the research page (the server enforces roles regardless). */
export function RequireAuth({ children, roles }: { children: ReactNode; roles?: string[] }) {
    const { state } = useAuth();
    const location = useLocation();
    if (state.status === "loading") return <Spinner label="Restoring your session" />;
    if (state.status === "anonymous")
        return <Navigate to="/login" replace state={{ from: location.pathname }} />;
    if (roles && !roles.includes(state.user.role))
        return <Navigate to="/app/research/new" replace />;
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
        // Lazy: the admin area and its chart library are a separate bundle.
        path: "/admin/*",
        element: (
            <RequireAuth roles={["admin", "security_analyst"]}>
                <Suspense fallback={<Spinner label="Loading the admin area" />}>
                    <AdminApp />
                </Suspense>
            </RequireAuth>
        ),
    },
    { path: "*", element: <Navigate to="/" replace /> },
];
