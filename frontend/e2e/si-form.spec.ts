import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("نموذج قرار العلاوة", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("demo_admin");
  await page.locator('input[type="password"]').first().fill("LocalTest!2026");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });
  await page.goto("/hr/salary-increases/new", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  const txt = (await page.locator("main").allInnerTexts()).join(" ");
  console.log("url", page.url());
  console.log("has طريقة التطبيق:", /طريقة التطبيق/.test(txt));
  console.log("options:", JSON.stringify((txt.match(/بند مستقل|ضم على الأساسي|نسبة|مبلغ/g) || []).slice(0, 8)));
  await page.screenshot({ path: "e2e/shots/33-salary-increase-form-1280.png", fullPage: true });
});
