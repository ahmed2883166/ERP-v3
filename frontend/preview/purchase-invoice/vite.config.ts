import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

// بناء معاينة فاتورة الشراء فقط (نموذج الإنشاء + وضع عرض المستند) للقطات الشاشة.
// ليست جزءًا من التطبيق: لا تُستورد من App.tsx ولا تدخل حزمة العميل.
// التشغيل: npx vite build --config preview/purchase-invoice/vite.config.ts ثم خدمة preview-purchase-dist.
export default defineConfig({
  root: resolve(__dirname),
  base: "./",
  plugins: [react()],
  build: {
    outDir: resolve(__dirname, "../../preview-purchase-dist"),
    emptyOutDir: true,
  },
});
