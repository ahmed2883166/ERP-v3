import { test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * صورة شاشة السلف بعد إضافة التجميد والسداد المباشر (٢٤ ديسمبر).
 *
 * الـAPI معترَض ببيانات واقعية: سلفة مجمّدة (سددها الموظف نقدًا خارج
 * المرتب) وسلفة نشطة، فالصورة تُظهر عمود «الخصم من المرتب» والشارة
 * وسجل السداد وأزرار التجميد/السداد.
 */

const OUT = path.resolve(process.cwd(), "e2e/shots");

const USER = {
  id: 1,
  username: "e2e",
  first_name: "مراجع",
  role: "admin",
  is_superuser: true,
  is_owner: true,
  branch: 1,
  company: 1,
  must_change_password: false,
  mfa_enrolled: true,
};

const PERMS = ["hr:view", "hr:create", "hr:edit", "hr:post", "hr:delete"];

const EMPLOYEES = [
  { id: 11, code: "E-1042", full_name_ar: "محمد عبد الرحمن السيد" },
  { id: 12, code: "E-1088", full_name_ar: "سارة إبراهيم حسن" },
];

const LOANS = [
  {
    id: 1,
    employee: 11,
    employee_name: "محمد عبد الرحمن السيد",
    company: 1,
    reference: "LOAN-2026-014",
    issue_date: "2026-09-01",
    principal: 20000,
    installment_count: 4,
    installment_amount: 5000,
    receivable_account: 3,
    disbursement_transaction: 91,
    disbursed_at: "2026-09-02T09:10:00Z",
    outstanding_balance: 12000,
    status: "active",
    is_frozen: true,
    frozen_at: "2026-12-10",
    frozen_reason: "سدد ٨٠٠٠ نقدًا خارج المرتب",
    unfrozen_at: null,
    notes: "",
    installments: [
      { id: 1, loan: 1, due_date: "2026-10-02", amount: 5000, paid_amount: 5000, status: "paid", paid_date: "2026-10-02" },
      { id: 2, loan: 1, due_date: "2026-11-02", amount: 5000, paid_amount: 5000, status: "paid", paid_date: "2026-11-02" },
      { id: 3, loan: 1, due_date: "2026-12-02", amount: 5000, paid_amount: 3000, status: "partial", paid_date: null },
      { id: 4, loan: 1, due_date: "2027-01-02", amount: 5000, paid_amount: 0, status: "due", paid_date: null },
    ],
    repayments: [
      {
        id: 7,
        loan: 1,
        amount: "8000.00",
        payment_date: "2026-12-15",
        treasury_transaction: 412,
        reversal_transaction: null,
        reversed_at: null,
        notes: "سداد نقدي من الموظف",
        created_at: "2026-12-15T11:00:00Z",
      },
    ],
  },
  {
    id: 2,
    employee: 12,
    employee_name: "سارة إبراهيم حسن",
    company: 1,
    reference: "LOAN-2026-015",
    issue_date: "2026-11-01",
    principal: 6000,
    installment_count: 3,
    installment_amount: 2000,
    receivable_account: 3,
    disbursement_transaction: 92,
    disbursed_at: "2026-11-02T09:10:00Z",
    outstanding_balance: 4000,
    status: "active",
    is_frozen: false,
    frozen_at: null,
    frozen_reason: "",
    unfrozen_at: null,
    notes: "",
    installments: [],
    repayments: [],
  },
];

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

for (const width of [1440, 1024]) {
  test(`صورة شاشة السلف مع التجميد والسداد المباشر — ${width}`, async ({ page }) => {
  await page.setViewportSize({ width, height: 1100 });
  await page.addInitScript(([user]) => {
    localStorage.setItem("erp_user", JSON.stringify(user));
    localStorage.setItem("erp_session", "1");
    localStorage.setItem("erp_token", "e2e-token");
    localStorage.setItem("erp_branch", "1");
  }, [USER] as const);

  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/permissions/me/")) {
      return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    }
    if (url.includes("/auth/me") || url.includes("/users/me")) {
      return route.fulfill({ json: USER });
    }
    if (url.includes("/hr/employee-loans/")) return route.fulfill({ json: LOANS });
    if (url.includes("/hr/employees/")) return route.fulfill({ json: EMPLOYEES });
    if (url.includes("/treasury/accounts/")) {
      return route.fulfill({
        json: [
          { id: 1, name: "الخزينة الرئيسية — طنطا", kind: "CASH" },
          { id: 2, name: "بنك مصر — حساب جاري", kind: "BANK" },
        ],
      });
    }
    if (url.includes("/accounting/accounts/")) {
      return route.fulfill({
        json: [
          { id: 3, code: "1150", name_ar: "سلف الموظفين" },
          { id: 4, code: "1100", name_ar: "النقدية بالصندوق" },
        ],
      });
    }
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
  });

  await page.goto("/hr/loans", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(900);
  // صف التفاصيل: الإجراءات في قائمة «…»، فنفتحها ثم نضغط «التفاصيل».
  const more = page.locator(".row-actions-more").first();
  if (await more.count()) {
    await more.click();
    await page.waitForTimeout(200);
    const details = page.getByRole("button", { name: "التفاصيل" }).first();
    if (await details.count()) {
      await details.click();
      await page.waitForTimeout(500);
    }
  }
  // لا تمرير أفقي: كود المرجع nowrap لا يجوز أن يوسّع الجدول عن الشاشة.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  await page.screenshot({ path: path.join(OUT, `loans-freeze-${width}.png`), fullPage: true });
  test.info().annotations.push({ type: "overflow", description: `${width}px: ${overflow}px` });
  if (overflow > 0) throw new Error(`تمرير أفقي ${overflow}px على عرض ${width}`);
  });
}
