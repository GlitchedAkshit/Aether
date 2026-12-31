import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    // Tauri and the sidecar's origin allow-list both expect exactly this port.
    port: 1420,
    strictPort: true,
    watch: { ignored: ["**/src-tauri/**", "**/sidecar/**"] },
  },
  build: { target: "esnext" },
  test: { include: ["src/**/*.test.ts"] },
});
