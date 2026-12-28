import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("ثلاث لقطات للمرتبات", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("demo_admin");
  await page.locator('input[type="password"]').first().fill("LocalTest!2026");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });

  await page.goto("/hr/payroll-settings?tab=items", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  console.log("items rows", await page.locator("table tbody tr").count());
  await page.screenshot({ path: "e2e/shots/32-payroll-settings-items-1280.png" });

  await page.goto("/hr/salary-increases", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  console.log("salary-increases url", page.url(), "rows", await page.locator("table tbody tr").count());
  const texts = await page.locator("main").allInnerTexts();
  console.log("has apply-method select:", /طريقة التطبيق/.test(texts.join(" ")));
  await page.screenshot({ path: "e2e/shots/33-salary-increases-1280.png" });

  await page.goto("/hr/payslips", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  console.log("payslips rows", await page.locator("table tbody tr").count());
  await page.screenshot({ path: "e2e/shots/34-payslips-1280.png" });
});
