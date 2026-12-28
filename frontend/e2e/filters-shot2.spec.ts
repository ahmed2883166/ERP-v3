import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("تشخيص الفلاتر", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("demo_admin");
  await page.locator('input[type="password"]').first().fill("LocalTest!2026");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });

  await page.goto("/retail/invoices", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  const dump = async (tag: string) => {
    const rows = await page.locator("table tbody tr").allInnerTexts();
    const checks = await page.locator('input[type="checkbox"]').count();
    console.log(`${tag}: rows=${rows.length} checks=${checks} :: ${JSON.stringify(rows.map((r) => r.replace(/\s+/g, " ").slice(0, 60)))}`);
  };
  await dump("invoices-default");
  const box = page.getByLabel("إخفاء المعكوس");
  console.log("checkbox visible", await box.isVisible().catch(() => false), "checked", await box.isChecked().catch(() => false));
  await box.uncheck();
  await page.waitForTimeout(1500);
  await dump("invoices-unchecked");

  for (const [path, name] of [["/retail/receipts","28-receipts"],["/retail/quotations","29-quotations"],["/retail/adjustments","30-adjustments"],["/hr/payroll","31-payroll"]] as const) {
    await page.goto(path, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2500);
    const chips = page.locator("button.chip, .filters button, div[style] button").filter({ hasText: /.+/ });
    const labels = await page.locator("button").allInnerTexts();
    console.log(`${name}: buttons=${JSON.stringify(labels.slice(0, 14))}`);
    const rows = await page.locator("table tbody tr").count();
    console.log(`${name}: rows=${rows}`);
  }
});
