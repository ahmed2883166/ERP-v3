import { defineConfig, devices } from "@playwright/test";

/**
 * سيناريو الشاشات: كل شاشة تفتح، بلا تمرير أفقي، وبلا أرقام مقصوصة.
 *
 * الهدف فحص التخطيط لا البيانات: الـAPI كله مُستجاب ببيانات فارغة أو واسعة
 * (انظر e2e/screens.spec.ts)، فالشاشة تُرسم بقشرة كاملة بلا سيرفر.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: {
    baseURL: "http://127.0.0.1:5199",
    trace: "off",
    screenshot: "only-on-failure",
    viewport: { width: 1280, height: 900 },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 900 } } }],
  webServer: {
    // في الـCI نخدم البناء الجاهز بدل dev server: `vite dev` على رنر بارد
    // بياخد أكتر من ١٢٠ ثانية في أول تحميل (تحويل الوحدات عند الطلب)، وكان
    // يفشل بخطأ «Timed out waiting 120000ms from config.webServer» قبل أي
    // شاشة. البناء يخلص قبل الاختبارات بخطوة `npm run build` في الـworkflow.
    command: process.env.CI ? "npx vite preview --port 5199 --strictPort" : "npm run dev -- --port 5199 --strictPort",
    url: "http://127.0.0.1:5199",
    reuseExistingServer: !process.env.CI,
    timeout: 300_000,
  },
});
