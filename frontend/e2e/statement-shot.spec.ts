import { test } from "@playwright/test";

const USER = {
  id: 1,
  username: "e2e",
  first_name: "م",
  role: "admin",
  is_superuser: true,
  is_owner: true,
  branch: 1,
  company: 1,
};

const STATEMENT = {
  company: 1,
  partner_type: "customer",
  partner_id: 1,
  partner_name: "شركة النيل للتجارة والتوريدات العمومية",
  date_from: "",
  date_to: "2026-12-23",
  opening_balance: "500000.00",
  lines: [
    { date: "2026-12-02", doc_type: "SALES_INVOICE", number: "INV-2026-000123", debit: "1234567.89", credit: "0.00", balance: "1734567.89" },
    { date: "2026-12-09", doc_type: "RECEIPT", number: "REC-2026-000045", debit: "0.00", credit: "234567.89", balance: "1500000.00" },
    { date: "2026-12-15", doc_type: "SALES_INVOICE", number: "INV-2026-000124", debit: "987654.32", credit: "0.00", balance: "2487654.32" },
  ],
  totals: { debit: "2222222.21", credit: "234567.89" },
  closing_balance: "2487654.32",
  advance_opening_balance: "100000.00",
  advance_lines: [
    { date: "2026-12-05", doc_type: "CUSTOMER_ADVANCE", number: "ADV-2026-000010", amount: "150000.00", balance: "250000.00" },
  ],
  advance_closing_balance: "250000.00",
  summary: { due: "2487654.32", advance: "250000.00", net: "2237654.32", due_label: "المستحق في الذمم", advance_label: "الدفعات المقدمة" },
};

for (const width of [1280, 1920]) {
  test(`partner-statement ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.addInitScript(([user]) => {
      localStorage.setItem("erp_user", JSON.stringify(user));
      localStorage.setItem("erp_session", "1");
      localStorage.setItem("erp_token", "t");
      localStorage.setItem("erp_branch", "1");
    }, [USER] as const);

    await page.route("**/api/**", async (route) => {
      const url = route.request().url();
      if (url.includes("/permissions/me/"))
        return route.fulfill({ json: { roles: ["admin"], permissions: [], company_permissions: [] } });
      if (url.includes("/auth/me") || url.includes("/users/me")) return route.fulfill({ json: USER });
      if (url.includes("/reports/partner-statement/")) return route.fulfill({ json: STATEMENT });
      if (url.includes("/partners/customers/"))
        return route.fulfill({ json: [{ id: 1, name: STATEMENT.partner_name, phone: "01000000001" }] });
      if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
      return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
    });

    await page.goto("/reports/partner-statement", { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(600);
    const select = page.locator("select").last();
    await select.selectOption({ index: 1 }).catch(() => undefined);
    await page.getByRole("button", { name: "عرض" }).first().click();
    await page.waitForTimeout(900);
    await page.screenshot({ path: `e2e/shots/partner-statement-${width}.png`, fullPage: true });
  });
}
