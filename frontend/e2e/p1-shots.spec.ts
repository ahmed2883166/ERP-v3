import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * صور مراجعة بصرية لشاشات الـP1 الجديدة — لا تحقق بيانات، تلتقط فقط.
 *
 * الـAPI كله معترَض ببيانات واقعية (مبالغ وأسماء عربية طويلة، وفاتورة خاسرة
 * بهامش سالب) لأن الغرض فحص التخطيط: عمود خارج الشاشة، تمرير أفقي، رقم
 * مقصوص، أو صف إجماليات مكسور. الصور في e2e/shots/.
 */

const OUT = path.resolve(process.cwd(), "e2e/shots");

function permissionCodes(): string[] {
  const out = new Set<string>();
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "__tests__" || entry.name === "node_modules") continue;
        walk(full);
      } else if (/\.tsx?$/.test(entry.name) && !entry.name.endsWith(".test.tsx")) {
        const text = fs.readFileSync(full, "utf8");
        for (const m of text.matchAll(/(?:hasPerm|hasCompanyPerm)\(\s*"([\w:]+)"/g)) out.add(m[1]);
        for (const m of text.matchAll(/perms=\{\[([^\]]+)\]\}/g)) {
          for (const c of m[1].matchAll(/"([\w:]+)"/g)) out.add(c[1]);
        }
        for (const m of text.matchAll(/perm="([\w:]+)"/g)) out.add(m[1]);
      }
    }
  };
  walk(path.resolve(process.cwd(), "src"));
  return [...out];
}

const PERMS = permissionCodes();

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

const INVOICE_ROWS = [
  {
    invoice_id: 101,
    number: "INV-2026-000123",
    invoice_date: "2026-12-03",
    customer_id: 1,
    customer_name: "شركة النيل للتجارة والتوريدات العمومية",
    net_sales: "8400.00",
    tax: "1176.00",
    cogs: "6100.00",
    gross_profit: "2300.00",
    gross_margin_pct: "27.38",
  },
  {
    invoice_id: 102,
    number: "INV-2026-000124",
    invoice_date: "2026-12-11",
    customer_id: 2,
    customer_name: "مؤسسة الدلتا للمقاولات والتوريدات",
    net_sales: "2150.50",
    tax: "301.07",
    cogs: "2480.00",
    gross_profit: "-329.50",
    gross_margin_pct: "-15.32",
  },
  {
    invoice_id: 103,
    number: "INV-2026-000125",
    invoice_date: "2026-12-19",
    customer_id: null,
    customer_name: "عميل نقدي",
    net_sales: "12750.00",
    tax: "1785.00",
    cogs: "9120.00",
    gross_profit: "3630.00",
    gross_margin_pct: "28.47",
  },
];

const INVOICE_PAYLOAD = {
  company: 1,
  branch_id: 1,
  date_from: "2026-12-01",
  date_to: "2026-12-31",
  activity: "retail",
  with_cost: true,
  rows: INVOICE_ROWS,
  total_net_sales: "23300.50",
  total_cogs: "17700.00",
  total_gross_profit: "5600.50",
};

const INVOICE_PAYLOAD_NO_COST = {
  ...INVOICE_PAYLOAD,
  with_cost: false,
  rows: INVOICE_ROWS.map((row) => ({ ...row, cogs: null, gross_profit: null, gross_margin_pct: null })),
  total_cogs: null,
  total_gross_profit: null,
};

const FIXTURES: Array<{ match: RegExp; json: unknown }> = [
  { match: /\/reports\/sales-by-invoice\//, json: INVOICE_PAYLOAD },
  {
    match: /\/core\/companies\//,
    json: [{ id: 1, name: "شركة النيل للتجارة والتوريدات", tax_number: "123-456-789", currency_code: "EGP", country: "EG" }],
  },
  {
    match: /\/core\/branches\//,
    json: [
      { id: 1, name: "الفرع الرئيسي", is_main: true },
      { id: 2, name: "فرع القاهرة", is_main: false },
    ],
  },
];

const SCREENS: Array<{ name: string; route: string; payload?: unknown }> = [
  { name: "sales-by-invoice", route: "/reports/sales-by-invoice" },
  { name: "sales-by-invoice-no-cost", route: "/reports/sales-by-invoice", payload: INVOICE_PAYLOAD_NO_COST },
];

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

for (const screen of SCREENS) {
  for (const width of [1280, 390]) {
    test(`صورة ${screen.name} عند ${width}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 1000 });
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
        if (screen.payload && /\/reports\/sales-by-invoice\//.test(url)) {
          return route.fulfill({ json: screen.payload });
        }
        for (const fixture of FIXTURES) {
          if (fixture.match.test(url)) return route.fulfill({ json: fixture.json });
        }
        if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
        return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
      });

      await page.goto(screen.route, { waitUntil: "domcontentloaded" });
      await expect(page.locator("table tbody tr").first()).toBeVisible();
      await page.waitForTimeout(300);

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, "تمرير أفقي").toBeLessThanOrEqual(1);

      await page.screenshot({ path: path.join(OUT, `${screen.name}-${width}.png`), fullPage: true });
    });
  }
}
