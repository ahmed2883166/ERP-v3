import { test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * مسح شامل لشاشات القوائم: يفتح كل مسار في App.tsx ويقيس التخطيط.
 *
 * يقيس لكل شاشة: تمرير أفقي، عمود خارج الشاشة، رقم/تاريخ مقصوص أو مكسور
 * على سطرين، خلية بعرض صفر، وصف أطول من المعتاد. الـAPI كله معترَض ببيانات
 * واسعة (مبلغ قصير 456.00 ومبالغ طويلة وأسماء عربية طويلة) — فحص تخطيط
 * لا بيانات، بلا سيرفر خلفي.
 *
 * التشغيل:
 *   npx vite build
 *   FROM=0 TO=50 WIDTHS=1280,1024 SHOT_DIR=shots npx playwright test -c playwright.audit.config.ts audit/sweep.spec.ts
 * يقبل ROUTES="/a,/b" لفحص مسارات بعينها، وSHOTS_ALL=1 لتصوير كل شاشة.
 */

const OUT = path.resolve(process.cwd(), "audit-out");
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

/** كل أكواد الصلاحيات المستخدمة في الواجهة — تُمنح كلها حتى تُرسم الشاشة
 *  بإجراءاتها (بدونها تتحول الشاشات المحمية إلى لوحة التحكم). */
function permissionCodes(): string[] {
  const codes = new Set<string>();
  for (const file of readAll(SRC)) {
    const text = fs.readFileSync(file, "utf8");
    for (const m of text.matchAll(/(?:hasPerm|hasCompanyPerm)\(\s*"([\w:]+)"/g)) codes.add(m[1]);
    for (const m of text.matchAll(/perms=\{\[([^\]]+)\]\}/g)) {
      for (const c of m[1].matchAll(/"([\w:]+)"/g)) codes.add(c[1]);
    }
    for (const m of text.matchAll(/perm="([\w:]+)"/g)) codes.add(m[1]);
  }
  return [...codes];
}

/** مسارات القوائم فقط: بلا معاملات، بلا شاشات إضافة/تعديل، بلا تحويلات. */
function listRoutes(): string[] {
  const app = fs.readFileSync(path.join(SRC, "App.tsx"), "utf8");
  const found = new Set<string>();
  for (const m of app.matchAll(/<Route\s+path="([^"]+)"\s+element=\{<([^>]*?)\/>\}/g)) {
    const route = m[1];
    if (route.includes("*") || route.includes(":")) continue;
    if (/\/(new|edit)$/.test(route)) continue;
    if (["/login", "/setup", "/reset-password", "/confirm-email"].includes(route)) continue;
    if (m[2].includes("Navigate")) continue;
    found.add(route);
  }
  return [...found].sort();
}

const ALL = process.env.ROUTES ? process.env.ROUTES.split(",") : listRoutes();
const PERMS = permissionCodes();
const FROM = Number(process.env.FROM ?? 0);
const TO = Number(process.env.TO ?? ALL.length);
const WIDTHS = (process.env.WIDTHS ?? "1280,1024").split(",").map(Number);
const SHOT_DIR = process.env.SHOT_DIR ?? "shots";
const SHOTS_ALL = process.env.SHOTS_ALL === "1";


/** Fixtures مكتوبة بإيد من interface كل شاشة — التقارير ما بترسمش بالموك
 *  العام لأن ردها كائن بمفاتيح محددة، مش قائمة مصفّحة. */
const HAND_FIXTURES: Record<string, unknown> = {
  "/reports/cash-flow/": {
    date_from: "2026-12-01", date_to: "2026-12-31", compare_year: 2025,
    prior_date_from: "2025-12-01", prior_date_to: "2025-12-31",
    current: { date_from: "2026-12-01", date_to: "2026-12-31", method: "direct",
      operating: { inflows: "125,000.00", outflows: "80,000.00", net: "45,000.00" },
      investing: { inflows: "10,000.00", outflows: "25,000.00", net: "-15,000.00" },
      financing: { inflows: "5,000.00", outflows: "2,000.00", net: "3,000.00" },
      net_cash_flow: "33,000.00", opening_cash: "100,000.00", closing_cash: "133,000.00", check_difference: "0.00" },
    prior: { date_from: "2025-12-01", date_to: "2025-12-31", method: "direct",
      operating: { inflows: "110,000.00", outflows: "75,000.00", net: "35,000.00" },
      investing: { inflows: "8,000.00", outflows: "20,000.00", net: "-12,000.00" },
      financing: { inflows: "4,000.00", outflows: "1,000.00", net: "3,000.00" },
      net_cash_flow: "26,000.00", opening_cash: "74,000.00", closing_cash: "100,000.00", check_difference: "0.00" },
    comparison: {
      operating: { current: "45,000.00", prior: "35,000.00", variance: "10,000.00", change_pct: "28.57" },
      investing: { current: "-15,000.00", prior: "-12,000.00", variance: "-3,000.00", change_pct: "-25.00" },
      financing: { current: "3,000.00", prior: "3,000.00", variance: "0.00", change_pct: "0.00" },
      net_cash_flow: { current: "33,000.00", prior: "26,000.00", variance: "7,000.00", change_pct: "26.92" },
      opening_cash: { current: "100,000.00", prior: "74,000.00", variance: "26,000.00", change_pct: "35.14" },
      closing_cash: { current: "133,000.00", prior: "100,000.00", variance: "33,000.00", change_pct: "33.00" },
      check_difference: { current: "0.00", prior: "0.00", variance: "0.00", change_pct: null },
    },
  },
  "/reports/sales-tax/": {
    company: 1, country: "EG", country_name_ar: "مصر", date_from: "2026-12-01", date_to: "2026-12-31",
    note_ar: "قراءة فقط",
    output: { sales_invoices: 12, sales_subtotal: "1,250,000.00", sales_tax: "175,000.00", sales_returns: 1, sales_returns_tax: "5,000.00", net_output_tax: "170,000.00" },
    input: { purchase_invoices: 9, purchase_subtotal: "800,000.00", purchase_tax: "112,000.00", purchase_tax_recoverable: "110,000.00", purchase_tax_non_recoverable: "2,000.00" },
    monthly: [{ month: "2026-12", output_tax: "170,000.00", input_tax: "110,000.00", net: "60,000.00" }],
  },
  "/reports/stock-ledger/": {
    date_from: "2026-12-01", date_to: "2026-12-31", count: 2, page: 1, page_size: 50, pages: 1,
    rows: [
      { date: "2026-12-03", product_id: 1, product_name: "صنف تجريبي طويل الاسم", warehouse_id: 1, warehouse_name: "المخزن الرئيسي", branch_name: "طنطا", kind: "GRN", kind_label: "إذن استلام", direction: "in", quantity: "1,234.500", unit_cost: "38.00", value: "46,911.00", source_type: "goods_receipt", source_id: "GRN-000123", balance_after: "5,432.100" },
      { date: "2026-12-11", product_id: 1, product_name: "صنف تجريبي طويل الاسم", warehouse_id: 1, warehouse_name: "المخزن الرئيسي", branch_name: "طنطا", kind: "INV", kind_label: "فاتورة مبيعات", direction: "out", quantity: "234.250", unit_cost: "38.00", value: "8,901.50", source_type: "sales_invoice", source_id: "INV-000456", balance_after: "5,197.850" },
    ],
    totals: { in_quantity: "1,234.500", out_quantity: "234.250", closing_quantity: "5,197.850" },
    reconciliation: { keys_checked: 4, ok: true, mismatches: [] },
    valuation: [], at_risk_count: 0,
  },
  "/tax/wht-report/": {
    date_from: "2026-12-01", date_to: "2026-12-31", note_ar: "قراءة فقط",
    suppliers: [{ supplier_id: 1, supplier_name: "مورد طويل الاسم للاختبار", invoices: 3, base: "120,000.00", wht_amount: "1,200.00" }],
    customers: [],
    totals: { supplier_base: "120,000.00", supplier_wht: "1,200.00", customer_base: "0.00", customer_wht: "0.00" },
  },
  "/reports/general-ledger/": {
    company: 1, account: "1100", account_name: "العملاء والمدينون", kind: "ASSET",
    date_from: "2026-12-01", date_to: "2026-12-31", opening_balance: "500,000.00",
    lines: [
      { date: "2026-12-02", entry_number: "JV-2026-000123", entry_id: 1, entry_status: "POSTED", description: "فاتورة مبيعات للعميل شركة النيل", debit: "125,000.00", credit: "0.00", balance: "625,000.00" },
      { date: "2026-12-09", entry_number: "JV-2026-000145", entry_id: 2, entry_status: "POSTED", description: "تحصيل من العميل", debit: "0.00", credit: "100,000.00", balance: "525,000.00" },
    ],
    totals: { debit: "125,000.00", credit: "100,000.00" }, closing_balance: "525,000.00",
    pagination: { page: 1, page_size: 50, total_rows: 2, total_pages: 1, has_next: false, has_prev: false },
  },
};

const USER = {
  id: 1, username: "e2e", first_name: "مراجع", role: "admin", is_superuser: true,
  is_owner: true, branch: 1, company: 1, must_change_password: false, mfa_enrolled: true,
};
const LONG = "شركة النيل للتجارة والتوريدات العمومية والمقاولات";
const ROWS = ["456.00", "1,234,567.89", "125,000.50"].map((total, i) => ({
  id: i + 1, code: `DOC-00000${i + 1}`, number: `INV-2026-00000${i + 1}`, doc_number: `DOC-2026-00000${i + 1}`,
  date: "2026-12-19", invoice_date: "2026-12-19", due_date: "2027-01-18", created_at: "2026-12-19T10:00:00Z",
  status: i === 1 ? "DRAFT" : "POSTED", status_display: i === 1 ? "مسودة" : "مُرحَّل",
  payment_status: i === 2 ? "PARTIAL" : "PAID",
  name: LONG, name_ar: LONG, customer_name: LONG, supplier_name: LONG, partner_name: LONG,
  employee_name: "محمد عبد الرحمن السيد", product_name: "صنف طويل الاسم لقياس التفاف النص في الجدول",
  warehouse_name: "المخزن الرئيسي — فرع طنطا", branch_name: "الفرع الرئيسي", notes: "ملاحظات",
  total, amount: total, balance: total, debit: total, credit: "0.00", net: total, subtotal: "400.00",
  quantity: "12.000", unit_price: "38.00", discount: "0.00", tax: "56.00", paid: "0.00", remaining: total,
  currency: "EGP", reference: `REF-${i + 1}`, description: "بيان تجريبي", type: "SALES_INVOICE",
  kind: "INVOICE", is_active: true,
}));

test("sweep", async ({ page }) => {
  test.setTimeout(900_000);
  await page.addInitScript(([user, perms]) => {
    localStorage.setItem("erp_user", JSON.stringify(user));
    localStorage.setItem("erp_session", "1");
    localStorage.setItem("erp_token", "e2e-token");
    localStorage.setItem("erp_branch", "1");
    localStorage.setItem("erp_company", "1");
    (window as unknown as { __E2E_PERMS__: string[] }).__E2E_PERMS__ = perms as string[];
  }, [USER, PERMS] as const);
  const pageErrors: string[] = [];
  page.on("pageerror", (e) => pageErrors.push(String(e.message ?? e).slice(0, 160)));

  await page.route("**/api/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/permissions/me/")) {
      return route.fulfill({ json: { roles: ["admin"], permissions: PERMS, company_permissions: PERMS } });
    }
    if (url.includes("/auth/me") || url.includes("/users/me")) return route.fulfill({ json: USER });
    if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
    // شكل واحد يرضي القوائم والتقارير: مفاتيح المصفوفة الشائعة كلها موجودة،
    // فالشاشات اللي بتقرا rows/lines/sections/items برضه بترسم جدول.
    const payload = {
      count: ROWS.length, results: ROWS, next: null, previous: null,
      rows: ROWS, lines: ROWS, items: ROWS, data: ROWS, details: ROWS,
      summary: ROWS, sections: ROWS, movements: ROWS, entries: ROWS,
      totals: { debit: "1,234,567.89", credit: "1,234,567.89", balance: "0.00", amount: "1,234,567.89", total: "1,234,567.89" },
      total: "1,234,567.89", amount: "1,234,567.89", balance: "0.00",
      date_from: "2026-12-01", date_to: "2026-12-31", as_of: "2026-12-31",
      period_a: { from: "2026-12-01", to: "2026-12-31", days: 31 },
      period_b: { from: "2025-12-01", to: "2025-12-31", days: 31 },
      note_ar: "قراءة فقط", read_only: true,
    };
    // تقارير بترجع كائنًا فيه rows/lines، وقوائم بترجع مصفوفة صافية —
    // الشاشات اللي بتعمل .filter على الرد كانت بتقع لو رجّعنا كائنًا.
    const isReport = /\/reports\/|trial-balance|aging|statement|cash-flow|analytics/i.test(url);
    return route.fulfill({ json: isReport ? payload : ROWS });
  });

  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    for (const route of ALL.slice(FROM, TO)) {
      await page.goto(route, { waitUntil: "domcontentloaded" });
      await page.waitForTimeout(900);
      const data = await page.evaluate(() => {
        // رقم أو تاريخ: مسموح بالفاصلة والنقطة والشرطة والشرطة المائلة
        const numRe = /^[\s\-−()]*[\d٠-٩][\d٠-٩.,٬/\s]*[\s%]?$/;
    const hand = Object.entries(HAND_FIXTURES).find(([apiPath]) => url.split("?")[0].endsWith(apiPath))?.[1];
    // المسار الأساسي فقط (بلا ?query وقبل أي مسار فرعي): /tax/withholding/settlements/
    // مش هو تقرير withholding، ولازم ياخد شكل القائمة.
    if (hand) return route.fulfill({ json: hand });
        const vw = window.innerWidth;
        type Table = { cls: string; w: number; sw: number; container: number; outside: number; rows: number };
        type Cell = { text: string; w: number; sw: number; lines: number; clipped: boolean; wrapped: boolean; cls: string; col: string };
        const tables: Table[] = [];
        const cells: Cell[] = [];
        for (const table of Array.from(document.querySelectorAll("table"))) {
          const r = table.getBoundingClientRect();
          if (r.width === 0) continue;
          const wrap = table.closest(".table-wrap") as HTMLElement | null;
          tables.push({
            cls: table.className, w: Math.round(r.width), sw: table.scrollWidth,
            container: wrap ? wrap.clientWidth : vw,
            outside: Math.max(0, Math.round(r.right - vw), Math.round(-r.left)),
            rows: table.querySelectorAll("tbody tr").length,
          });
          const headers = Array.from(table.querySelectorAll("thead th")).map((th) => (th.textContent ?? "").trim());
          for (const tr of Array.from(table.querySelectorAll("tbody tr")).slice(0, 8)) {
            Array.from(tr.querySelectorAll("td")).forEach((td, i) => {
              const text = (td.textContent ?? "").trim();
              if (!text || text.length > 40) return;
              if (!numRe.test(text)) return;
              // خلية مركّبة (رقم + سطر فرعي): السطر الثاني ليس كسرًا للرقم
              const composite = td.childElementCount > 0;
              const range = document.createRange();
              range.selectNodeContents(td);
              const rects = Array.from(range.getClientRects()).filter((x) => x.width > 0.5 && x.height > 0.5);
              const lines = new Set(rects.map((x) => Math.round(x.top))).size;
              cells.push({
                text, w: td.clientWidth, sw: td.scrollWidth, lines,
                clipped: td.scrollWidth > td.clientWidth + 1,
                wrapped: !composite && lines > 1,
                cls: td.className, col: headers[i] ?? `#${i}`,
              });
            });
          }
        }
        return {
          docOverflow: document.documentElement.scrollWidth - vw,
          tables, cells,
          rowHeights: Array.from(document.querySelectorAll("table tbody tr")).slice(0, 8)
            .map((tr) => Math.round(tr.getBoundingClientRect().height)),
          title: (document.querySelector("h1,h2,.page-title")?.textContent ?? "").trim().slice(0, 70),
        };
      });

      const tableOverflow = data.tables.filter((t) => t.sw > t.container + 1 || t.outside > 0);
      const clipped = data.cells.filter((c) => c.clipped);
      const wrapped = data.cells.filter((c) => c.wrapped);
      const zero = data.cells.filter((c) => c.w <= 2);
      const tall = data.rowHeights.filter((h) => h > 96);
      const rec = {
        route, width, title: data.title, docOverflow: data.docOverflow, tables: data.tables.length,
        tableOverflow, clipped: clipped.slice(0, 6), wrapped: wrapped.slice(0, 6), zero: zero.slice(0, 4),
        tallRows: tall.length, maxRowH: Math.max(0, ...data.rowHeights),
      };
      if (rec.tables === 0) rec.errors = pageErrors.slice(-2);
      fs.mkdirSync(OUT, { recursive: true });
      fs.appendFileSync(path.join(OUT, `sweep-${width}.jsonl`), JSON.stringify(rec) + "\n");
      const flagged = rec.docOverflow > 0 || tableOverflow.length > 0 || clipped.length > 0 ||
        wrapped.length > 0 || zero.length > 0 || tall.length > 0;
      if ((flagged || SHOTS_ALL) && process.env.SHOTS !== "0") {
        fs.mkdirSync(path.join(OUT, SHOT_DIR), { recursive: true });
        const safe = route.replace(/[^\w]+/g, "_") || "root";
        await page.screenshot({ path: path.join(OUT, SHOT_DIR, `${safe}-${width}.png`), fullPage: true });
      }
    }
  }
});
