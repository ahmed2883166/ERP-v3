import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("تسميات فلاتر الحالة", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("demo_admin");
  await page.locator('input[type="password"]').first().fill("LocalTest!2026");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });
  for (const path of ["/retail/quotations", "/retail/adjustments", "/hr/payroll"]) {
    await page.goto(path, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2500);
    const labels = await page.locator("main button").allInnerTexts();
    console.log(`${path}: ${JSON.stringify(labels.map((t) => t.trim()))}`);
  }
});
