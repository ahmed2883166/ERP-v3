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
    await page.goto("/cheques", { waitUntil: "domcontentloaded" });
    const desktopActions = page.locator(".table--mobile-cards tbody td.row-actions").first();
    await expect(desktopActions).toBeVisible();
    await expect(desktopActions.locator("button:visible")).toHaveCount(1);
    await desktopActions.locator(".row-actions-more").click();
    const desktopMenu = page.locator(".row-actions-pop--only[role=menu]").last();
    await expect(desktopMenu).toBeVisible();
    await expect(desktopMenu.getByRole("button", { name: "مرفقات" })).toBeVisible();
  });
});
