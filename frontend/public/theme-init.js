// Apply the saved or system theme before first paint (no flash of the wrong theme).
// A file, not an inline script, so the Content-Security-Policy can forbid inline scripts.
(function () {
    var saved = localStorage.getItem("theme");
    var dark = saved ? saved === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.classList.toggle("dark", dark);
})();
