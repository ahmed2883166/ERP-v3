import { test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/** صور مراجعة لشاشة الأطراف الموحّدة (٢٧/١٢): نوع الطرف بيحدد الحقول.
 *  الـAPI معترَض: كل نوع بيرجّع صف واحد، فالصورة توضّح الأعمدة والبطاقة. */

const OUT = path.resolve(process.cwd(), "e2e/shots");

const PERMS = [
  "reports:view", "partners:view", "contracting:view", "medical:view", "logistics:view",
  "retail:view", "purchasing:view", "accounting:view", "core:manage", "permissions:manage",
  "modules:view", "audit:view", "backup:view", "import_export:view", "notifications:view",
  "alerts:view", "hr:view", "assets:view", "services:view", "restaurant:view",
  "cartrade:view", "foreigntrade:view", "tax:view", "treasury:view", "cheques:view",
  "custody:view", "budgets:view", "accruals:view", "cost_centers:view", "petty_cash:view",
  "cash_commitments:view", "procurement:view", "warehouses:view", "approvals:view",
  "currency:view", "reconciliation:view", "price_lists:view",
];

const USER = {
  id: 1, username: "e2e", first_name: "مراجع", role: "admin", is_superuser: true,
  is_owner: true, branch: 1, company: 1, must_change_password: false, mfa_enrolled: true,
};

const CUSTOMER = {
  id: 1, name: "شركة النور للتجارة", phone: "01000000001", email: "nour@example.com",
  tax_number: "100-200", address: "طنطا — شارع البحر", credit_limit: 50000, outstanding: 12000,
  credit_status: "ok", payment_terms_days: 30, payment_term: 1, discount_percent: 2,
  discount_fixed: 0, opening_balance: 0,
};

const SUPPLIER = { id: 2, name: "مورد الدلتا", phone: "01000000002", outstanding: 3000, payment_term: 1 };

const SUBCONTRACTOR = { id: 3, name: "مقاول النيل", specialty: "نجارة", phone: "01000000003", tax_number: "300-400", is_active: true };

const PATIENT = {
  id: 4, name: "مريض أحمد", phone: "01000000004", age: 40, gender: "MALE", blood_type: "O+",
  chronic_conditions: "سكر", allergies: "بنسلين", insurance_company: "مصر للتأمين",
  insurance_policy_number: "POL-9", insurance_coverage_pct: 80,
};

const OWNER = {
  id: 5, owner: 9, owner_name: "صاحب العربية محمد", owner_phone: "01000000005",
  country_display: "مصر", vehicles_count: 2, notes: "خط القاهرة — الإسكندرية",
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
    if (url.includes("/modules/my-menus/")) {
      return route.fulfill({ json: JSON.parse(fs.readFileSync(path.join(process.cwd(), "e2e/menus.json"), "utf8")) });
    }
    if (url.includes("/partners/customers/")) return route.fulfill({ json: [CUSTOMER] });
    if (url.includes("/partners/suppliers/")) return route.fulfill({ json: [SUPPLIER] });
    if (url.includes("/partners/payment-terms/")) return route.fulfill({ json: [{ id: 1, name: "آجل 30 يوم", days: 30 }] });
    if (url.includes("/contracting/subcontractors/")) return route.fulfill({ json: [SUBCONTRACTOR] });
    if (url.includes("/medical/patients/")) return route.fulfill({ json: [PATIENT] });
    if (url.includes("/logistics/owner-profiles/")) return route.fulfill({ json: [OWNER] });
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });
});

test("الأطراف — العميل وبطاقته", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/parties");
  await page.waitForTimeout(900);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "parties-clients.png"), fullPage: true });
  await page.getByRole("button", { name: "البطاقة" }).first().click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, "parties-client-card.png"), fullPage: true });
});

test("الأطراف — تاب المرضى وبطاقة المريض", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/parties?party=patient");
  await page.waitForTimeout(900);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "parties-patients.png"), fullPage: true });
  await page.getByRole("button", { name: "البطاقة" }).first().click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, "parties-patient-card.png"), fullPage: true });
});

test("الأطراف — أصحاب العربيات", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/parties?party=owner");
  await page.waitForTimeout(900);
  fs.mkdirSync(OUT, { recursive: true });
  await page.screenshot({ path: path.join(OUT, "parties-owners.png"), fullPage: true });
});
