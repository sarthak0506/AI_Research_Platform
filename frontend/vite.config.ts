/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";

// Same origin in every mode: the dev server proxies /api to the API (127.0.0.1:API_PORT) and nginx
// does the same in the image, so the refresh cookie (SameSite=Strict, path /api/v1/auth) works
// without CORS.
const apiTarget = process.env.API_URL ?? `http://127.0.0.1:${process.env.API_PORT ?? "18000"}`;

export default defineConfig({
    plugins: [react(), tailwindcss()],
    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
    server: {
        host: "127.0.0.1",
        port: 5173,
        proxy: { "/api": { target: apiTarget, changeOrigin: false } },
    },
    build: { sourcemap: false, target: "es2023" },
    test: {
        environment: "jsdom",
        globals: true,
        setupFiles: ["./src/test-setup.ts"],
        include: ["src/**/*.test.{ts,tsx}"],
    },
});
