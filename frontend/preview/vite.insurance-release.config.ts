import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

export default defineConfig({
  root: resolve(__dirname),
  base: "./",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../preview-ins-dist"),
    emptyOutDir: true,
    rollupOptions: { input: resolve(__dirname, "insurance-release.html") },
  },
});
