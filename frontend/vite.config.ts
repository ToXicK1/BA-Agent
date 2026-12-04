/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": process.env.BIP_API_URL ?? "http://127.0.0.1:8400" } },
  // cssMinify is off because its native binary is blocked by Windows Application Control (docs/adr/0002).
  build: { chunkSizeWarningLimit: 900, cssMinify: false },
  test: { environment: "jsdom", globals: true },
});
