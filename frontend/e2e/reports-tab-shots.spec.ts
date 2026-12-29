import { test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/** صور مراجعة: تاب «التقارير» جوه الموديولات + الأعمار الموحدة بعد الدمج.
 *  الـAPI معترَض: القوائم من سجل الموديولات الحقيقي (module_meta). */

const OUT = path.resolve(process.cwd(), "e2e/shots");
const MENUS = JSON.parse(fs.readFileSync(path.join(process.cwd(), "e2e/menus.json"), "utf8"));

const PERMS = [
  "reports:view", "retail:view", "purchasing:view", "hr:view", "hr:view_payroll",
  "assets:view", "contracting:view", "services:view", "logistics:view", "medical:view",
  "restaurant:view", "cartrade:view", "foreigntrade:view", "tax:view", "partners:view",
  "accounting:view", "treasury:view", "cheques:view", "custody:view", "core:manage",
  "permissions:manage", "modules:view", "audit:view", "backup:view", "import_export:view",
  "notifications:view", "alerts:view", "budgets:view", "accruals:view", "cost_centers:view",
  "petty_cash:view", "cash_commitments:view", "procurement:view", "warehouses:view",
  "approvals:view", "currency:view", "reconciliation:view", "price_lists:view",
];

const USER = {
  id: 1, username: "e2e", first_name: "مراجع", role: "admin", is_superuser: true,
  is_owner: true, branch: 1, company: 1, must_change_password: false, mfa_enrolled: true,
};

const settlement = (code: string) => ({
  account_code: code,
  direction: code === "1100" ? "مدين" : "دائن",
  rows_total: "1000.00",
  subledger_total: "1000.00",
  unallocated: "0.00",
  ledger_balance: "1000.00",
  ledger_debit_balance: "1000.00",
  basis: "دفتر الأستاذ",
  note: "",
  reconciled: true,
});

const UNIFIED = {
  as_of: "2026-12-27",
  unallocated_total: "0.00",
  subcontractor_2000: "0.00",
  settlement: [settlement("1100"), settlement("2000")],
  sides: [
    {
      key: "ar",
      title: "أعمار الذمم المدينة",
      account_code: "1100",
      rows: [
        { partner_id: 1, partner_name: "شركة النور للتجارة", current: "0.00", "1_30": "2000.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00", total: "2000.00", advances: "0.00", net_total: "2000.00", overdue: "0.00", zero_balance: false },
      ],
      buckets: { current: "0.00", "1_30": "2000.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00" },
      total: "2000.00", advances: "0.00", net_total: "2000.00", overdue: "0.00",
      settlement: settlement("1100"),
    },
    {
      key: "ap",
      title: "أعمار الذمم الدائنة",
      account_code: "2000",
      rows: [
        { partner_id: 2, partner_name: "مورد الدلتا", current: "0.00", "1_30": "1000.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00", total: "1000.00", advances: "0.00", net_total: "1000.00", overdue: "0.00", zero_balance: false },
        { partner_id: 3, partner_name: "مورد مسدَّد بالكامل", current: "0.00", "1_30": "0.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00", total: "0.00", advances: "0.00", net_total: "0.00", overdue: "0.00", zero_balance: true },
      ],
      buckets: { current: "0.00", "1_30": "1000.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00" },
      total: "1000.00", advances: "0.00", net_total: "1000.00", overdue: "0.00",
      settlement: settlement("2000"),
    },
  ],
};

const PROJECT_PROFIT = {
  date_to: null,
  count: 1,
  rows: [{
    project_id: 7, project_name: "مشروع النيل", client_name: "شركة النيل", status: "ACTIVE",
    budget: "1000000.00", contract_value: "1200000.00", revenue: "600000.00", total_cost: "450000.00",
    gross_profit: "150000.00", profit_after_adjustments: "150000.00", margin_pct: "25.00",
    billed_pct: "50.00", outstanding: "600000.00", estimate_at_completion: "900000.00",
    forecast_variance: "100000.00", over_budget: false,
  }],
  totals: { contract_value: "1200000.00", revenue: "600000.00", total_cost: "450000.00", gross_profit: "150000.00", outstanding: "600000.00", estimate_at_completion: "900000.00" },
  total_margin_pct: "25.00", loss_projects: 0, over_budget_projects: 0, basis_ar: "", read_only: true,
};

const CONTROL_GAPS = {
  as_of: "2026-12-27",
  gap_count: 1,
  gap_total: "350.00",
  unmapped_count: 2,
  basis: "المصدر: دفتر الأستاذ مقابل الدفتري الفرعي",
  rows: [
    { code: "1100", account: "العملاء", control_for: "العملاء", subledger_total: "12000.00", ledger_balance: "12350.00", difference: "350.00", status: "فرق" },
    { code: "1200", account: "المخزون", control_for: "المخزون", subledger_total: "8000.00", ledger_balance: "8000.00", difference: "0.00", status: "مطابق" },
  ],
};

const REORDER = {
  as_of: null,
  count: 2,
  total_suggested_quantity: "120.00",
  total_net_quantity: "90.00",
  total_estimated_value: "4500.00",
  rows: [
    { product_id: 11, product_name: "ورق A4", sku: "P-11", branch_id: 1, branch_name: "طنطا", branch_quantity: "5.00", reorder_level: "50.00", suggested_quantity: "80.00", incoming_quantity: "20.00", net_suggested_quantity: "60.00", purchase_price: "25.00", estimated_value: "1500.00" },
    { product_id: 12, product_name: "حبر طابعة", sku: "P-12", branch_id: 1, branch_name: "طنطا", branch_quantity: "2.00", reorder_level: "20.00", suggested_quantity: "40.00", incoming_quantity: "10.00", net_suggested_quantity: "30.00", purchase_price: "100.00", estimated_value: "3000.00" },
  ],
};

const BOOK_VALUE = {
  rows_needing_review: 1,
  branches: [
    { branch_id: 1, branch_name: "طنطا", inventory_book_value: "50000.00", gl_1200_balance: "51200.00", difference: "1200.00", needs_review: true },
    { branch_id: 2, branch_name: "القاهرة", inventory_book_value: "30000.00", gl_1200_balance: "30000.00", difference: "0.00", needs_review: false },
  ],
};

test.beforeEach(async ({ page }) => {
  await page.addInitScript(
    ([user, perms]) => {
      localStorage.setItem("erp_user", JSON.stringify(user));
      localStorage.setItem("erp_session", "1");
      localStorage.setItem("erp_token", "e2e-token");
      localStorage.setItem("erp_branch", "1");
      (window as unknown as { __E2E_PERMS__: string[] }).__E2E_PERMS__ = perms as string[];
    },
    [USER, PERMS] as const,
  );
  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/permissions/me/")) {
      return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    }
    if (url.includes("/auth/me") || url.includes("/users/me")) return route.fulfill({ json: USER });
    if (url.includes("/modules/my-menus/")) return route.fulfill({ json: MENUS });
    if (url.includes("/reports/unified-aging/")) return route.fulfill({ json: UNIFIED });
    if (url.includes("/contracting/projects/")) {
      return route.fulfill({ json: [{ id: 7, name: "مشروع النيل" }, { id: 9, name: "مشروع الدلتا" }] });
    }
    if (url.includes("/reports/project-profitability/")) return route.fulfill({ json: PROJECT_PROFIT });
    if (url.includes("/reports/control-account-gaps/")) return route.fulfill({ json: CONTROL_GAPS });
    if (url.includes("/reports/reorder-suggestions/")) return route.fulfill({ json: REORDER });
    if (url.includes("/reports/inventory-book-value-reconciliation/")) return route.fulfill({ json: BOOK_VALUE });
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });
});

test("sidebar: tab التقارير جوه الموديولات", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1400 });
  await page.goto("/reports/unified-aging");
  await page.waitForTimeout(800);
  const sidebar = page.locator("#app-sidebar");
  // افتح كل الأقسام والتابات الفرعية (كليكات متتالية مع إعادة المحاولة)
  for (let round = 0; round < 6; round += 1) {
    await page.evaluate(() => {
      for (const button of Array.from(
        document.querySelectorAll<HTMLButtonElement>("#app-sidebar button[aria-expanded='false']"),
      )) {
        button.click();
      }
    });
    await page.waitForTimeout(120);
  }
  await page.waitForTimeout(500);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "reports-tab-sidebar.png") });
  await sidebar.screenshot({ path: path.join(OUT, "reports-tab-sidebar-only.png") });
});

test("الأعمار الموحدة: فلتر الأرصدة الصفرية", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await page.goto("/reports/unified-aging");
  await page.getByLabel("إظهار الأرصدة الصفرية").check();
  await page.waitForTimeout(500);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "unified-aging-zero.png"), fullPage: true });
});

test("ربحية المشاريع: فلتر المشروع (بديل تقارير تكلفة المشاريع)", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/reports/project-profitability");
  await page.waitForTimeout(700);
  await page.locator("select").last().selectOption("7").catch(() => {});
  await page.waitForTimeout(500);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "project-profitability-filter.png"), fullPage: true });
});

test("فجوات الحسابات الرقابية", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/reports/control-account-gaps");
  await page.waitForTimeout(800);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "control-account-gaps.png"), fullPage: true });
});

test("مقترحات إعادة الطلب", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/reports/reorder-suggestions");
  await page.waitForTimeout(800);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "reorder-suggestions.png"), fullPage: true });
});

test("مطابقة قيمة المخزون بالدفتر", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/reports/inventory-book-value-reconciliation");
  await page.waitForTimeout(800);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "inventory-book-value.png"), fullPage: true });
});

test("كشف حساب موحّد: تابات نوع الطرف", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/reports/statement");
  await page.waitForTimeout(800);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "statement-unified.png"), fullPage: false });
});
