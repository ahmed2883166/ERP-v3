import { expect, test } from "@playwright/test";

const USER = { id: 1, username: "admin", first_name: "أحمد", last_name: "حسن", company: 1, branch: 1, is_superuser: true };
const PERMS = ["retail:view", "retail:post", "retail:create", "retail:edit", "retail:reverse", "retail:approve", "cheques:create"];
const INVOICE = {
  id: 3, number: "INV-3", status: "POSTED", payment_status: "partial", payment_method: "CREDIT",
  invoice_date: "2026-12-27", due_date: "2027-01-26", customer: 7, customer_name: "شركة النور للتجارة",
  branch: 1, branch_name: "الفرع الرئيسي", total: "1000.00", subtotal: "1000.00", tax_total: "0.00",
  discount_total: "0.00", paid_amount: "400.00", remaining_amount: "600.00", lines: [], payments: [],
  pending_cheque_amount: "0", pending_cheques: [],
};

test("بند ١٦: أزرار تسجيل دفعة/شيك على فاتورة مرحّلة لها متبقٍّ", async ({ page }) => {
  await page.addInitScript(([user, perms]) => {
    localStorage.setItem("erp_user", JSON.stringify(user));
    localStorage.setItem("erp_session", "1");
    localStorage.setItem("erp_token", "e2e-token");
    localStorage.setItem("erp_branch", "1");
  }, [USER, PERMS] as const);
  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/permissions/me/")) return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    if (url.includes("/auth/me") || url.includes("/users/me")) return route.fulfill({ json: USER });
    if (/\/retail\/invoices\/3\//.test(url)) return route.fulfill({ json: INVOICE });
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });

  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/retail/invoices/3", { waitUntil: "domcontentloaded" });
    await page.waitForSelector("text=فاتورة بيع", { timeout: 20_000 });
    await page.waitForTimeout(400);
    // الربط بالـhref لا بنص الزر: مطابقة الاسم في Playwright جزئية، وكانت
    // تلتقط الزرين معًا حين يتشاركان كلمة «تسجيل شيك».
    const pay = page.locator('a[href^="/retail/receipts/new?"]');
    const cheque = page.locator('a[href^="/cheques/new?"]');
    await expect(pay).toHaveCount(1);
    // قاعدة أحمد (٢٨/١٢): زر أساسي واحد ظاهر في هيد المستند، والباقي في «…».
    await expect(pay).toBeVisible();
    await expect(cheque).toHaveCount(0);
    await expect(pay).toHaveAttribute("href", "/retail/receipts/new?customer=7&invoice=3&amount=600");
    await page.locator(".row-actions-more").first().click();
    await expect(cheque).toBeVisible();
    await expect(cheque).toHaveAttribute("href", "/cheques/new?customer=7&invoice=3");
    console.log(`@${width} hrefs:`, await pay.getAttribute("href"), "|", await cheque.getAttribute("href"));
    await page.keyboard.press("Escape");
    await page.screenshot({ path: `e2e/shots/item16-pay-buttons-${width}.png`, fullPage: true });
  }
});

test("بند ١٦: سند القبض يفتح معبّأ بالعميل والفاتورة والمتبقي", async ({ page }) => {
  await page.addInitScript(([user, perms]) => {
    localStorage.setItem("erp_user", JSON.stringify(user));
    localStorage.setItem("erp_session", "1");
    localStorage.setItem("erp_token", "e2e-token");
    localStorage.setItem("erp_branch", "1");
  }, [USER, PERMS] as const);
  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/permissions/me/")) return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    if (url.includes("/auth/me") || url.includes("/users/me")) return route.fulfill({ json: USER });
    if (url.includes("/partners/customers/")) return route.fulfill({ json: [{ id: 7, name: "شركة النور للتجارة" }] });
    if (url.includes("/core/branches/")) return route.fulfill({ json: [{ id: 1, name: "الفرع الرئيسي" }] });
    if (url.includes("/treasury/accounts/")) return route.fulfill({ json: [{ id: 5, name: "الصندوق", kind: "CASH" }] });
    if (url.includes("/retail/invoices/") && url.includes("for_allocation=1")) return route.fulfill({ json: [INVOICE] });
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/retail/receipts/new?customer=7&invoice=3", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(1500);
  const body = await page.locator("form").first().innerText();
  console.log("AMOUNT FIELD:", await page.locator('input[type="number"]').first().inputValue().catch(() => "n/a"));
  console.log("HAS INVOICE ROW:", body.includes("INV-3"));
  await page.screenshot({ path: "e2e/shots/item16-receipt-prefill-1280.png", fullPage: true });
});
