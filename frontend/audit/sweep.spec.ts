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
    const isReport = /\/reports\/|\/tax\/|trial-balance|budgets|aging|statement|cash-flow|analytics/i.test(url);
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
