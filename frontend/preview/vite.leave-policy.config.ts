import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

// بناء معاينة شاشة سياسة الإجازات فقط (لا تدخل حزمة العميل).
export default defineConfig({
  root: resolve(__dirname),
  base: "./",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../preview-leave-policy-dist"),
    emptyOutDir: true,
    rollupOptions: { input: resolve(__dirname, "leave-policy.html") },
  },
});
