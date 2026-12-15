/** The /admin area: loaded on demand (its own bundle, with the chart library), so users who never
 * open it never download it. The server checks the role on every admin endpoint; the guards here
 * only keep people away from pages whose requests would be refused. */
import type { ReactNode } from "react";
import { Navigate, NavLink, Outlet, Route, Routes, useNavigate } from "react-router";

import { ThemeToggle } from "@/components/layout/AppShell";
import { Button } from "@/components/ui";
import { Agents } from "@/dashboards/Agents";
import { Audit } from "@/dashboards/Audit";
import { Evaluations } from "@/dashboards/Evaluations";
import { Gateway } from "@/dashboards/Gateway";
import { Guardrails } from "@/dashboards/Guardrails";
import { Memory } from "@/dashboards/Memory";
import { Models } from "@/dashboards/Models";
import { Overview } from "@/dashboards/Overview";
import { RunDetail } from "@/dashboards/RunDetail";
import { Runs } from "@/dashboards/Runs";
import { Security } from "@/dashboards/Security";
import { SecurityRunDetail } from "@/dashboards/SecurityRunDetail";
import { System } from "@/dashboards/System";
import { Users } from "@/dashboards/Users";
import { useAuth } from "@/services/auth";

type Role = "admin" | "security_analyst";

export const ADMIN_NAV: { to: string; label: string; roles: Role[] }[] = [
    { to: "/admin", label: "Overview", roles: ["admin"] },
    { to: "/admin/runs", label: "Runs", roles: ["admin"] },
    { to: "/admin/agents", label: "Agents", roles: ["admin"] },
    { to: "/admin/gateway", label: "Gateway", roles: ["admin"] },
    { to: "/admin/memory", label: "Memory & cache", roles: ["admin"] },
    { to: "/admin/guardrails", label: "Guardrails", roles: ["admin", "security_analyst"] },
    { to: "/admin/security", label: "Security evaluation", roles: ["admin", "security_analyst"] },
    { to: "/admin/evaluations", label: "Evaluations", roles: ["admin"] },
    { to: "/admin/models", label: "Models", roles: ["admin"] },
    { to: "/admin/users", label: "Users", roles: ["admin"] },
    { to: "/admin/system", label: "System", roles: ["admin"] },
    { to: "/admin/audit", label: "Audit log", roles: ["admin"] },
];

function useRole(): string {
    const { state } = useAuth();
    return state.status === "signed_in" ? state.user.role : "";
}

/** Admin-only page: a security analyst is sent to the pages they may use. */
function AdminOnly({ children }: { children: ReactNode }) {
    return useRole() === "admin" ? <>{children}</> : <Navigate to="/admin/guardrails" replace />;
}

function AdminShell() {
    const { state, logout } = useAuth();
    const role = useRole();
    const navigate = useNavigate();
    const items = ADMIN_NAV.filter((item) => item.roles.includes(role as Role));
    return (
        <div className="flex min-h-screen flex-col md:flex-row">
            <a
                href="#main"
                className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-10 focus:rounded focus:bg-white focus:p-2 dark:focus:bg-slate-900"
            >
                Skip to content
            </a>
            <aside className="border-b border-slate-200 p-4 md:w-56 md:border-b-0 md:border-r dark:border-slate-800">
                <p className="mb-1 text-lg font-semibold">ResearchOS</p>
                <p className="mb-4 text-sm text-slate-600 dark:text-slate-400">Administration</p>
                <nav aria-label="Admin">
                    <ul className="flex flex-wrap gap-1 md:flex-col">
                        {items.map((item) => (
                            <li key={item.to}>
                                <NavLink
                                    to={item.to}
                                    end={item.to === "/admin"}
                                    className={({ isActive }) =>
                                        `block rounded-md px-3 py-2 text-sm ${isActive ? "bg-sky-100 font-medium text-sky-900 dark:bg-sky-900/50 dark:text-sky-100" : "hover:bg-slate-100 dark:hover:bg-slate-800"}`
                                    }
                                >
                                    {item.label}
                                </NavLink>
                            </li>
                        ))}
                        <li className="md:mt-4">
                            <NavLink
                                to="/app/research/new"
                                className="block rounded-md px-3 py-2 text-sm hover:bg-slate-100 dark:hover:bg-slate-800"
                            >
                                Back to research
                            </NavLink>
                        </li>
                    </ul>
                </nav>
            </aside>
            <div className="flex min-w-0 flex-1 flex-col">
                <header className="flex items-center justify-end gap-2 border-b border-slate-200 px-4 py-2 dark:border-slate-800">
                    <ThemeToggle />
                    {state.status === "signed_in" && (
                        <>
                            <span className="text-sm text-slate-600 dark:text-slate-300">
                                {state.user.email}
                            </span>
                            <Button
                                variant="secondary"
                                onClick={() => void logout().then(() => navigate("/login"))}
                            >
                                Sign out
                            </Button>
                        </>
                    )}
                </header>
                <main id="main" className="mx-auto w-full max-w-6xl flex-1 p-4 md:p-6">
                    <Outlet />
                </main>
            </div>
        </div>
    );
}

const page = (element: ReactNode) => <AdminOnly>{element}</AdminOnly>;

export default function AdminApp() {
    return (
        <Routes>
            <Route element={<AdminShell />}>
                <Route index element={page(<Overview />)} />
                <Route path="runs" element={page(<Runs />)} />
                <Route path="runs/:runId" element={page(<RunDetail />)} />
                <Route path="agents" element={page(<Agents />)} />
                <Route path="gateway" element={page(<Gateway />)} />
                <Route path="memory" element={page(<Memory />)} />
                <Route path="guardrails" element={<Guardrails />} />
                <Route path="security" element={<Security />} />
                <Route path="security/:runId" element={<SecurityRunDetail />} />
                <Route path="evaluations" element={page(<Evaluations />)} />
                <Route path="models" element={page(<Models />)} />
                <Route path="users" element={page(<Users />)} />
                <Route path="system" element={page(<System />)} />
                <Route path="audit" element={page(<Audit />)} />
                <Route path="*" element={<Navigate to="/admin" replace />} />
            </Route>
        </Routes>
    );
}
