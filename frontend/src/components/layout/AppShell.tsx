import { NavLink, Outlet, useNavigate } from "react-router";

import { setTheme, useTheme, type Theme } from "@/app/theme";
import { Button } from "@/components/ui";
import { useAuth } from "@/services/auth";

const NAV = [
    { to: "/app/research/new", label: "New research" },
    { to: "/app/history", label: "History" },
    { to: "/app/memory", label: "Memory" },
    { to: "/app/settings", label: "Settings" },
];

export function ThemeToggle() {
    const theme = useTheme();
    const next: Theme = theme === "dark" ? "light" : "dark";
    return (
        <Button
            variant="ghost"
            aria-label={`Switch to ${next} theme`}
            onClick={() => setTheme(next)}
        >
            {theme === "dark" ? "Light theme" : "Dark theme"}
        </Button>
    );
}

export function AppShell() {
    const { state, logout } = useAuth();
    const navigate = useNavigate();
    const isStaff =
        state.status === "signed_in" && ["admin", "security_analyst"].includes(state.user.role);
    return (
        <div className="flex min-h-screen flex-col md:flex-row">
            <a
                href="#main"
                className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-10 focus:rounded focus:bg-white focus:p-2 dark:focus:bg-slate-900"
            >
                Skip to content
            </a>
            <aside className="border-b border-slate-200 p-4 md:w-56 md:border-b-0 md:border-r dark:border-slate-800">
                <p className="mb-4 text-lg font-semibold">ResearchOS</p>
                <nav aria-label="Main">
                    <ul className="flex flex-wrap gap-1 md:flex-col">
                        {[...NAV, ...(isStaff ? [{ to: "/admin", label: "Admin" }] : [])].map(
                            (item) => (
                                <li key={item.to}>
                                    <NavLink
                                        to={item.to}
                                        className={({ isActive }) =>
                                            `block rounded-md px-3 py-2 text-sm ${isActive ? "bg-sky-100 font-medium text-sky-900 dark:bg-sky-900/50 dark:text-sky-100" : "hover:bg-slate-100 dark:hover:bg-slate-800"}`
                                        }
                                    >
                                        {item.label}
                                    </NavLink>
                                </li>
                            ),
                        )}
                    </ul>
                </nav>
            </aside>
            <div className="flex flex-1 flex-col">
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
                <main id="main" className="mx-auto w-full max-w-5xl flex-1 p-4 md:p-6">
                    <Outlet />
                </main>
            </div>
        </div>
    );
}
