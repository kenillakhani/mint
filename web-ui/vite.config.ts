import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Build output lives inside the Python package so `mint serve` works without Node installed.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/mint/web/dist", emptyOutDir: true, chunkSizeWarningLimit: 1500 },
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8765", "/lab": "http://127.0.0.1:8765", "/static": "http://127.0.0.1:8765" } },
});
