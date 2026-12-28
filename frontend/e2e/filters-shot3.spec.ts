import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("صور الفلاتر", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("demo_admin");
  await page.locator('input[type="password"]').first().fill("LocalTest!2026");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });

  await page.goto("/retail/invoices", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  await page.screenshot({ path: "e2e/shots/27a-hide-reversed-on-1280.png" });
  console.log("invoices default rows", JSON.stringify(await page.locator("table tbody tr").allInnerTexts()));
  await page.getByLabel("إخفاء المعكوس").uncheck();
  await page.waitForTimeout(1500);
  await page.screenshot({ path: "e2e/shots/27b-hide-reversed-off-1280.png" });
  console.log("invoices unchecked rows", (await page.locator("table tbody tr").count()));

  const pages: [string, string][] = [
    ["/retail/receipts", "28-receipts"],
    ["/retail/quotations", "29-quotations"],
    ["/retail/adjustments", "30-adjustments"],
    ["/hr/payroll", "31-payroll"],
  ];
  const statusLabels = ["الكل", "مسودة", "مرحّل", "معكوس", "ملغى"];
  for (const [path, name] of pages) {
    await page.goto(path, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2500);
    const main = page.locator("main");
    const chips = main.locator("button");
    const labels = (await chips.allInnerTexts()).map((t) => t.trim()).filter((t) => statusLabels.includes(t));
    console.log(`${name}: chips=${JSON.stringify(labels)} rows=${await page.locator("table tbody tr").count()}`);
    await page.screenshot({ path: `e2e/shots/${name}-all-1280.png` });
    for (const label of labels) {
      if (label === "الكل") continue;
      await main.getByRole("button", { name: label, exact: true }).first().click();
      await page.waitForTimeout(1600);
      const rows = await page.locator("table tbody tr").count();
      console.log(`${name}: ${label} rows=${rows}`);
      await page.screenshot({ path: `e2e/shots/${name}-${label}-1280.png` });
    }
  }
});
