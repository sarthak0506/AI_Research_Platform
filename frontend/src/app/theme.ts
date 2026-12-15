/** Light/dark theme: the system preference until the user picks one; the choice is remembered. */
import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark";

const listeners = new Set<() => void>();

export function currentTheme(): Theme {
    return document.documentElement.classList.contains("dark") ? "dark" : "light";
}

export function setTheme(theme: Theme): void {
    document.documentElement.classList.toggle("dark", theme === "dark");
    localStorage.setItem("theme", theme);
    listeners.forEach((notify) => notify());
}

function subscribe(notify: () => void): () => void {
    listeners.add(notify);
    return () => listeners.delete(notify);
}

/** The current theme; every component using it re-renders when any of them changes it. */
export function useTheme(): Theme {
    return useSyncExternalStore(subscribe, currentTheme);
}
