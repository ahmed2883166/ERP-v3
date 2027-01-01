import { test } from "@playwright/test";

test.use({ baseURL: "http://127.0.0.1:5199" });

test("شاشة ربط الحسابات بعد شريط البحث والفلتر", async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.locator('input[name="username"], input[type="text"], input[autocomplete="username"]').first().fill("oracle");
  await page.locator('input[type="password"]').first().fill("Oracle-Demo-12345");
  await page.locator('button[type="submit"], form button').first().click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 30_000 });

  await page.goto("/accounting/account-mapping", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(4000);
  console.log("ERR", JSON.stringify(await page.locator(".alert-danger").allInnerTexts()));
  const toolbar = page.locator("main").innerText();
  console.log("HAS_COUNTER", /مربوط/.test(toolbar));
  await page.screenshot({ path: "e2e/shots/80-mapping-toolbar.png" });

  const search = page.getByLabel("بحث في ربط الحسابات");
  await search.fill("إيداعات");
  await page.waitForTimeout(1200);
  console.log("FILTERED_ROWS", await page.locator("main").innerText().then((t) => t.includes("إيداعات في الطريق")));
  await page.screenshot({ path: "e2e/shots/81-mapping-search.png" });

  await search.fill("");
  await page.getByRole("button", { name: "وريني غير المربوط بس" }).click();
  await page.waitForTimeout(1200);
  await page.screenshot({ path: "e2e/shots/82-mapping-unlinked.png" });
});
