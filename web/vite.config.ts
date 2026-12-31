import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  worker: { format: "es" },
  build: { chunkSizeWarningLimit: 1200 },
  server: { proxy: { "/api": process.env.API_URL ?? "http://127.0.0.1:8000" } },
});
