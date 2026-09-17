import path from "node:path";
import { fileURLToPath } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const root = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  base: "/admin-ui/",
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": path.resolve(root, "src") },
  },
  build: {
    outDir: path.resolve(root, "../app/admin/static"),
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
    // `/admin/` only — a `/admin` prefix would swallow `/admin-ui/`.
    proxy: {
      "/admin/": "http://127.0.0.1:8000",
    },
  },
  preview: {
    port: 4173,
  },
});
