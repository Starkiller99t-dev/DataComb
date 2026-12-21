import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = process.env.TDB_API_URL ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // `.app.github.dev` lets the dev server answer through a GitHub Codespaces forwarded port.
  server: { port: 5173, proxy: { "/api": api }, allowedHosts: [".app.github.dev"] },
  preview: { port: 5173, proxy: { "/api": api }, allowedHosts: [".app.github.dev"] },
  build: { chunkSizeWarningLimit: 1500 },
});
