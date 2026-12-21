import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

/// <reference types="vitest" />

export default defineConfig({
  plugins: [react(), tailwindcss()],
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: false,
      },
      "/health": {
        target: "http://127.0.0.1:8765",
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules")) return undefined;
          if (id.includes("/@codemirror/lang-")) {
            return "vendor-codemirror-languages";
          }
          if (id.includes("/@lezer/")) {
            return "vendor-lezer";
          }
          if (
            id.includes("/@codemirror/") ||
            id.includes("/@marijn/") ||
            id.includes("/style-mod/") ||
            id.includes("/w3c-keyname/") ||
            id.includes("/crelt/")
          ) {
            return "vendor-codemirror-core";
          }
          return undefined;
        },
      },
    },
  },
});
