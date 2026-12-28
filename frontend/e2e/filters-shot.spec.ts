import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("فلاتر الحالة وإخفاء المعكوس", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("demo_admin");
  await page.locator('input[type="password"]').first().fill("LocalTest!2026");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });

  // إخفاء المعكوس: الفاتورة الوحيدة معكوسة
  await page.goto("/retail/invoices", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(2500);
  const rowsBefore = await page.locator("table tbody tr").count();
  await page.screenshot({ path: "e2e/shots/27a-hide-reversed-on.png" });
  const box = page.getByLabel("إخفاء المعكوس");
  await box.uncheck();
  await page.waitForTimeout(1200);
  const rowsAfter = await page.locator("table tbody tr").count();
  console.log(`hideReversed: rows default=${rowsBefore} afterUncheck=${rowsAfter}`);
  await page.screenshot({ path: "e2e/shots/27b-hide-reversed-off.png" });

  // فلاتر الحالة
  const pages: [string, string][] = [
    ["/retail/receipts", "28-receipts"],
    ["/retail/quotations", "29-quotations"],
    ["/retail/adjustments", "30-adjustments"],
    ["/hr/payroll", "31-payroll"],
  ];
  for (const [path, name] of pages) {
    await page.goto(path, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2500);
    const rows = await page.locator("table tbody tr").count();
    console.log(`${name}: rows=${rows}`);
    await page.screenshot({ path: `e2e/shots/${name}-all-1280.png` });
    const select = page.locator("select").filter({ has: page.locator("option") }).first();
    const options = await select.locator("option").evaluateAll((els) => els.map((e) => (e as HTMLOptionElement).value));
    console.log(`${name}: options=${JSON.stringify(options)}`);
    for (const value of options.filter((v) => v)) {
      await select.selectOption(value);
      await page.waitForTimeout(1500);
      const filtered = await page.locator("table tbody tr").count();
      const label = await select.locator(`option[value="${value}"]`).innerText();
      console.log(`${name}: status=${value} (${label}) rows=${filtered}`);
      await page.screenshot({ path: `e2e/shots/${name}-${value}-1280.png` });
    }
  }
});
