import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("صور فلاتر الحالة الأربعة", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("demo_admin");
  await page.locator('input[type="password"]').first().fill("LocalTest!2026");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });

  const pages: [string, string][] = [
    ["/retail/quotations", "29-quotations"],
    ["/retail/adjustments", "30-adjustments"],
    ["/hr/payroll", "31-payroll"],
  ];
  for (const [path, name] of pages) {
    await page.goto(path, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2600);
    const select = page.locator('label:has-text("الحالة") select').first();
    const exists = await select.count();
    const before = await page.locator("table tbody tr").allInnerTexts();
    console.log(`${name}: select=${exists} rows=${before.length}`);
    await page.screenshot({ path: `e2e/shots/${name}-all-1280.png` });
    if (!exists) continue;
    const options = await select.locator("option").evaluateAll((els) =>
      els.map((e) => ({ value: (e as HTMLOptionElement).value, label: e.textContent ?? "" })),
    );
    console.log(`${name}: options=${JSON.stringify(options)}`);
    for (const opt of options.filter((o) => o.value)) {
      await select.selectOption(opt.value);
      await page.waitForTimeout(1500);
      const rows = await page.locator("table tbody tr").allInnerTexts();
      console.log(`${name}: ${opt.label} rows=${rows.length} :: ${JSON.stringify(rows.map((r) => r.replace(/\s+/g, " ").slice(0, 40)))}`);
      await page.screenshot({ path: `e2e/shots/${name}-${opt.value}-1280.png` });
    }
  }

  // إيصالات التحصيل: شرائح
  await page.goto("/retail/receipts", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(2600);
  const receipts = await page.locator("table tbody tr").allInnerTexts();
  console.log(`28-receipts: all rows=${receipts.length} :: ${JSON.stringify(receipts.map((r) => r.replace(/\s+/g, " ").slice(0, 40)))}`);
  await page.screenshot({ path: "e2e/shots/28-receipts-all-1280.png" });
  for (const label of ["مرحّل", "معكوس"]) {
    await page.locator("main").getByRole("button", { name: label, exact: true }).first().click();
    await page.waitForTimeout(1500);
    const rows = await page.locator("table tbody tr").allInnerTexts();
    console.log(`28-receipts: ${label} rows=${rows.length} :: ${JSON.stringify(rows.map((r) => r.replace(/\s+/g, " ").slice(0, 40)))}`);
    await page.screenshot({ path: `e2e/shots/28-receipts-${label}-1280.png` });
  }
});
