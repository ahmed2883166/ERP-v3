import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * سيناريو الشاشات الثابت — يُشغَّل بعد كل دفعة.
 *
 * يفتح كل مسار في App.tsx على عرض ١٢٨٠ ويتحقق من:
 *  1. الشاشة رُسمت (مافيش ErrorBoundary ولا «تعذّر التحميل»).
 *  2. صفر تمرير أفقي: عرض المستند لا يتجاوز النافذة.
 *  3. صفر أرقام/نصوص مقصوصة: أي عنصر بلا scroll أفقي مطلوب لا يفيض محتواه.
 *
 * الـAPI كله مُعترَض: لا سيرفر خلفي. البيانات واسعة عن قصد (أرقام طويلة)
 * حتى يظهر القص لو وُجد.
 */

const SRC = path.resolve(process.cwd(), "src");

function readAll(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "__tests__" || entry.name === "node_modules") continue;
      readAll(full, out);
    } else if (/\.tsx?$/.test(entry.name) && !entry.name.endsWith(".test.tsx")) {
      out.push(full);
    }
  }
  return out;
}

function routes(): string[] {
  const app = fs.readFileSync(path.join(SRC, "App.tsx"), "utf8");
  const found = new Set<string>();
  for (const m of app.matchAll(/<Route\s+path="([^"]+)"/g)) {
    const route = m[1];
    if (route.includes("*") || route.includes(":")) continue;
    if (["/login", "/setup", "/reset-password", "/confirm-email"].includes(route)) continue;
    found.add(route);
  }
  return [...found].sort();
}

function permissionCodes(): string[] {
  const codes = new Set<string>();
  for (const file of readAll(SRC)) {
    const text = fs.readFileSync(file, "utf8");
    for (const m of text.matchAll(/(?:hasPerm|hasCompanyPerm)\(\s*"([\w:]+)"/g)) codes.add(m[1]);
    for (const m of text.matchAll(/perms=\{\[([^\]]+)\]\}/g)) {
      for (const c of m[1].matchAll(/"([\w:]+)"/g)) codes.add(c[1]);
    }
  }
  return [...codes];
}

const PERMS = permissionCodes();
const ROUTES = routes();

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

/** بيانات واسعة: أرقام طويلة وأسماء عربية طويلة تكشف القص والفيض. */
const WIDE_ROW = {
  id: 1,
  code: "DOC-000000000001",
  name: "اسم طويل جدًا لصنف أو مستند يقيس قص النص في الأعمدة الضيقة",
  name_ar: "اسم طويل جدًا لصنف أو مستند يقيس قص النص في الأعمدة الضيقة",
  date: "2026-12-19",
  status: "POSTED",
  status_display: "مُرحَّل",
  total: "1234567890.12",
  amount: "1234567890.12",
  balance: "1234567890.12",
  debit: "1234567890.12",
  credit: "1234567890.12",
  quantity: "123456.789",
  unit_price: "1234567890.12",
  customer_name: "شركة طويلة الاسم للاختبار التجاري والمحاسبي",
  supplier_name: "مورد طويل الاسم للاختبار التجاري والمحاسبي",
};

test.describe("الشاشات: فتح بلا تمرير أفقي وبلا أرقام مقصوصة", () => {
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
      if (url.includes("/auth/me") || url.includes("/users/me")) {
        return route.fulfill({ json: USER });
      }
      if (route.request().method() !== "GET") {
        return route.fulfill({ json: { id: 1 } });
      }
      // قائمة مُصفّحة أو مصفوفة — الشاشات تقبل الاثنين.
      return route.fulfill({ json: { count: 1, results: [WIDE_ROW], next: null, previous: null } });
    });
  });

  test("dec25 billing shows the complete date and net amount at 390px", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route("**/api/contracting/billings/?*", async (route) => route.fulfill({ json: [{
      ...WIDE_ROW,
      number: "BILL-001",
      project_name: "مشروع اختبار المستخلصات",
      billing_date: "2025-12-27",
      net_amount: "1234567890.12",
    }] }));
    await page.goto("/contracting/billings");
    const row = page.locator("table tbody tr").filter({ hasText: "BILL-001" });
    await expect(row).toBeVisible();
    await row.scrollIntoViewIfNeeded();
    await page.screenshot({ path: testInfo.outputPath("billings-390.png") });
    for (const value of ["27/12/2025", "1,234,567,890.12"]) {
      const cell = row.getByText(value, { exact: true });
      await expect(cell).toBeVisible();
      const fullyVisible = await cell.evaluate((el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        const text = range.getBoundingClientRect();
        const bounds = el.closest("td")!.getBoundingClientRect();
        return text.width > 0 && text.height > 0 && text.left >= Math.max(bounds.left, 0) - 1
          && text.right <= Math.min(bounds.right, innerWidth) + 1
          && text.top >= bounds.top - 1 && text.bottom <= bounds.bottom + 1;
      });
      expect(fullyVisible, value).toBe(true);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  });

  test("dec25 reopening preserves the reason on the 2,000 / 29,700 budget retry", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const year = { id: 1, name: "2025", start_date: "2025-01-01", end_date: "2025-12-31", is_closed: true };
    let reopened = false;
    await page.route("**/api/core/fiscal-years/?*", async (route) =>
      route.fulfill({ json: [{ ...year, is_closed: !reopened }] }));
    const requests: Array<{ reason: string; confirmation?: string }> = [];
    await page.route("**/api/core/fiscal-years/1/reopen/?*", async (route) => {
      const reason = route.request().postDataJSON().reason;
      const confirmation = route.request().headers()["x-confirm-budget-overrun"];
      requests.push({ reason, confirmation });
      if (!confirmation) return route.fulfill({ status: 409, json: {
        code: "budget_overrun_confirmation_required", detail: "الموازنة 2,000 والمصروف 29,700. تأكيد التجاوز؟",
      } });
      reopened = true;
      return route.fulfill({ json: { ...year, is_closed: false } });
    });
    await page.goto("/accounting/fiscal-years");
    await page.getByTitle("إجراءات أخرى").first().click();
    await page.getByRole("button", { name: "إعادة فتح", exact: true }).click();
    const dialog = page.getByRole("dialog");
    const confirm = dialog.getByRole("button", { name: "تأكيد إعادة الفتح" });
    await expect(confirm).toBeDisabled();
    const reason = "تصحيح تصنيف المصروف";
    await dialog.getByLabel("سبب إعادة فتح السنة").fill(`  ${reason}  `);
    await page.screenshot({ path: testInfo.outputPath("fiscal-year-reopen-390.png") });
    const warningPromise = page.waitForEvent("dialog");
    await confirm.click({ noWaitAfter: true });
    const warning = await warningPromise;
    expect(warning.message()).toContain("2,000");
    expect(warning.message()).toContain("29,700");
    await warning.accept();
    await expect(page.getByText(/تمت إعادة فتح السنة 2025/)).toBeVisible();
    expect(requests).toEqual([{ reason, confirmation: undefined }, { reason, confirmation: "true" }]);
  });

  test("dec25 partners do not request disabled price lists", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route("**/api/modules/available/?*", async (route) =>
      route.fulfill({ json: [{ code: "price_lists", is_active: false }] }));
    let optionalReads = 0;
    await page.route("**/api/price_lists/price-lists/?*", async (route) => {
      optionalReads += 1;
      return route.fulfill({ status: 403, json: { detail: "وحدة قوائم الأسعار غير مفعّلة" } });
    });
    await page.route("**/api/partners/customers/?*", async (route) =>
      route.fulfill({ json: [{ ...WIDE_ROW, name: "عميل تجريبي" }] }));
    const availability = page.waitForResponse((response) => response.url().includes("/modules/available/"));
    await page.goto("/partners");
    await availability;
    await expect(page.getByText("عميل تجريبي", { exact: true })).toBeVisible();
    await expect(page.getByText("وحدة قوائم الأسعار غير مفعّلة")).toHaveCount(0);
    expect(optionalReads).toBe(0);
    await page.screenshot({ path: testInfo.outputPath("partners-390.png") });
  });

  test("dec25 invoices keep the form available without the optional price-list module", async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route("**/api/modules/available/?*", async (route) =>
      route.fulfill({ json: [{ code: "price_lists", is_active: false }] }));
    let optionalReads = 0;
    await page.route("**/api/price_lists/price-lists/?*", async (route) => {
      optionalReads += 1;
      return route.fulfill({ status: 403, json: { detail: "وحدة قوائم الأسعار غير مفعّلة" } });
    });
    const availability = page.waitForResponse((response) => response.url().includes("/modules/available/"));
    await page.goto("/retail/invoices/new");
    await availability;
    // التابات: قسم «بيانات اختيارية» بقى داخل تاب «بيانات إضافية» — الدوسة على التاب أولًا.
    await page.getByRole("tab", { name: "بيانات إضافية" }).click();
    const details = page.getByText(/بيانات اختيارية/);
    await details.click();
    await expect(page.getByText("مرجع أمر شراء العميل (PO)", { exact: true })).toBeVisible();
    await expect(page.getByText("قائمة الأسعار (اختياري)")).toHaveCount(0);
    expect(optionalReads).toBe(0);
    await details.scrollIntoViewIfNeeded();
    await page.screenshot({ path: testInfo.outputPath("invoices-390.png") });
  });

  // كل مسار تست مستقل: فشل شاشة لا يمنع فحص الباقي، والتقرير يسمّي الشاشة.
  for (const route of ROUTES) {
    test(`شاشة ${route}`, async ({ page }) => {
      const failures: string[] = [];
      await page.goto(route, { waitUntil: "domcontentloaded" });
      // ننتظر ظهور الجدول فعليًا (أو حالة فراغ صريحة) — 200ms كانت تقيس قبل الرسم.
      await page
        .waitForFunction(
          () => {
            const txt = document.body.innerText || "";
            return document.querySelectorAll("table").length > 0 || /لا توجد بيانات|لا توجد سجلات|لا توجد نتائج مطابقة في القائمة/.test(txt);
          },
          undefined,
          { timeout: 4000, polling: 100 },
        )
        .catch(() => {});
      await page.waitForTimeout(150);

      const crashed = await page.evaluate(() => {
        const body = document.body.innerText || "";
        return /حدث خطأ غير متوقع|Something went wrong|تعذّر تحميل الصفحة/.test(body);
      });
      if (crashed) {
        failures.push(`${route} — الشاشة انهارت (ErrorBoundary)`);
        expect(failures, failures.join("\n")).toEqual([]);
        return;
      }

      const metrics = await page.evaluate(() => {
        const docOverflow = document.documentElement.scrollWidth - window.innerWidth;
        const clipped: string[] = [];
        for (const el of Array.from(document.querySelectorAll<HTMLElement>("body *"))) {
          const style = window.getComputedStyle(el);
          if (style.overflowX !== "visible" && style.overflowX !== "clip") continue;
          if (style.textOverflow === "ellipsis") continue;
          const over = el.scrollWidth - el.clientWidth;
          if (el.clientWidth > 0 && over > 2 && el.children.length === 0) {
            clipped.push(`${el.tagName.toLowerCase()}.${el.className || "-"} (+${over}px)`);
          }
        }
        return { docOverflow, clipped: clipped.slice(0, 5) };
      });

      if (metrics.docOverflow > 1) {
        failures.push(`${route} — تمرير أفقي ${metrics.docOverflow}px`);
      }
      if (metrics.clipped.length) {
        failures.push(`${route} — نص/رقم مقصوص: ${metrics.clipped.join(" · ")}`);
      }

      expect(failures, failures.join("\n")).toEqual([]);
    });
  }

  test("جداول الفواتير والشيكات تقرأ كبطاقات كاملة بلا تمرير عند 560px", async ({ page }) => {
    await page.setViewportSize({ width: 560, height: 900 });

    for (const route of ["/retail/invoices", "/purchasing/invoices", "/cheques"]) {
      await page.goto(route, { waitUntil: "domcontentloaded" });
      const table = page.locator(".table--mobile-cards").first();
      await expect(table).toBeVisible();
      const row = table.locator("tbody tr").first();
      await expect(row).toBeVisible();
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(560);
      const labelsPresent = await row.locator("td").evaluateAll((cells) =>
        cells.every((cell) => cell.hasAttribute("data-mobile-label") || (cell as HTMLTableCellElement).colSpan > 1),
      );
      expect(labelsPresent).toBe(true);
      await expect(table.locator("tbody td.row-actions .row-actions-more")).toBeVisible();
      await table.locator("tbody td.row-actions .row-actions-more").click();
      const actionMenu = page.locator(".row-actions-pop--compact[role=menu]").last();
      await expect(actionMenu).toBeVisible();
      await expect(actionMenu.getByRole("button", { name: route === "/cheques" ? "مرفقات" : "تفاصيل" })).toBeVisible();
    }

    await page.setViewportSize({ width: 1280, height: 900 });
    // شيك مستحق: الإجراءات الأساسية (تعديل · تحصيل/صرف · إلغاء) تظهر في الصف.
    await page.route("**/api/cheques/cheques/?*", (route) =>
      route.fulfill({
        json: [
          {
            ...WIDE_ROW,
            id: 1,
            status: "PENDING",
            status_display: "مستحق",
            kind: "RECEIVED",
            cheque_number: "200211",
            partner_name: "سور ماركت الوفاء",
            due_date: "2027-01-03",
            amount: "9400.00",
            remaining_amount: "9400.00",
          },
        ],
      }),
    );
    await page.goto("/cheques", { waitUntil: "domcontentloaded" });
    // على الديسكتوب: الإجراءات الأساسية ظاهرة في الصف (٣ أزرار + «…»)،
    // والباقي — ومنه «مرفقات» — داخل القائمة.
    const desktopActions = page.locator(".table--mobile-cards tbody td.row-actions").first();
    await expect(desktopActions).toBeVisible();
    // قرار أحمد (٢٨/١٢): «إلغاء» انتقلت جوّه «…» (cheques-row-cleanup) عشان
    // الصف ما يبقاش مبعثر — الصف بقى زرارين أساسيين + «…».
    await expect(desktopActions.locator(".row-actions-primary button:visible")).toHaveCount(2);
    await desktopActions.locator(".row-actions-more").click();
    const desktopMenu = page.locator(".row-actions-pop[role=menu]").last();
    await expect(desktopMenu).toBeVisible();
    await expect(desktopMenu.getByRole("button", { name: "مرفقات" })).toBeVisible();
    // الحارس يفضل شغال: «إلغاء» موجودة ومتاحة جوّه القائمة، مش اتشالت.
    await expect(desktopMenu.getByRole("button", { name: "إلغاء" })).toBeVisible();
  });
});
