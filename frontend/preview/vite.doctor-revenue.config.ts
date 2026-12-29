import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

// بناء معاينة تقرير إيراد الأطباء فقط (لا يدخل حزمة العميل).
export default defineConfig({
  root: resolve(__dirname),
  base: "./",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../preview-doctor-revenue-dist"),
    emptyOutDir: true,
    rollupOptions: { input: resolve(__dirname, "doctor-revenue.html") },
  },
});
