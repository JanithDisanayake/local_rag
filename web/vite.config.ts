import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// `npm run dev` forwards /api to a running `python -m interface.server`.
const server = process.env.LOCALRAG_API_URL ?? "http://127.0.0.1:8765";
const token = process.env.LOCALRAG_API_TOKEN;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  build: {
    outDir: "dist",
    // The window uses the system's web view. Tailwind 4 needs these or newer.
    target: ["safari16.4", "chrome111", "edge111", "firefox128"],
  },
  server: {
    proxy: {
      "/api": { target: server, headers: token ? { "X-LocalRAG-Token": token } : {} },
    },
  },
  test: { include: ["src/**/*.test.ts"] },
});
