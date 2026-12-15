import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { ThemeToggle } from "@/components/layout/AppShell";

afterEach(() => {
    document.documentElement.classList.remove("dark");
    localStorage.clear();
});

describe("theme", () => {
    it("keeps every toggle in step and remembers the choice", async () => {
        render(
            <>
                <ThemeToggle />
                <ThemeToggle />
            </>,
        );
        const [first] = screen.getAllByRole("button", { name: "Switch to dark theme" });
        await userEvent.click(first!);
        expect(document.documentElement).toHaveClass("dark");
        expect(localStorage.getItem("theme")).toBe("dark");
        expect(screen.getAllByRole("button", { name: "Switch to light theme" })).toHaveLength(2);
    });
});
