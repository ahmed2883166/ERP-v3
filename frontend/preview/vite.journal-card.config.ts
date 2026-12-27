import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

export default defineConfig({
  root: resolve(__dirname),
  base: "./",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../preview-journal-dist"),
    emptyOutDir: true,
    rollupOptions: { input: resolve(__dirname, "journal-card.html") },
  },
});
