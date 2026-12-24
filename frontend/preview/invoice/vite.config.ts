import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

// بناء معاينة فاتورة البيع فقط (نموذج الإنشاء + وضع عرض المستند) للقطات الشاشة.
// ليست جزءًا من التطبيق: لا تُستورد من App.tsx ولا تدخل حزمة العميل.
// التشغيل: npx vite build --config preview/invoice/vite.config.ts ثم خدمة preview-invoice-dist.
export default defineConfig({
  root: resolve(__dirname),
  base: "./",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../../preview-invoice-dist"),
    emptyOutDir: true,
  },
});
