import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

// بناء معاينة شاشات الموارد البشرية/الأصول فقط (للقطات الشاشة).
// ليست جزءًا من التطبيق: لا تُستورد من App.tsx ولا تدخل حزمة العميل.
// التشغيل: npx vite build --config preview/hr/vite.config.ts ثم خدمة preview-hr-dist.
export default defineConfig({
  root: resolve(__dirname),
  base: "./",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../preview-hr-dist"),
    emptyOutDir: true,
  },
});
