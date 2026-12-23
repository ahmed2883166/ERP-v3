import { test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * صور مراجعة بصرية لدفعة توحيد الجداول (B) — لا تحقق، تلتقط فقط.
 *
 * الـAPI كله معترَض ببيانات واقعية (مبالغ طويلة، أسماء عربية طويلة) لأن
 * الغرض فحص التخطيط: عمود خارج الشاشة، تمرير أفقي، رقم مقصوص، أو صف
 * إجماليات مكسور. الصور في e2e/shots/.
 */

const OUT = path.resolve(process.cwd(), "e2e/shots");

/** كل أكواد الصلاحيات المستخدمة في الواجهة — تُمنح كلها حتى تُرسم الشاشة
 *  بإجراءاتها (بدونها تُحوَّل الشاشات المحمية إلى لوحة التحكم). */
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

const PERIODS = {
  period_a: { from: "2026-12-01", to: "2026-12-31", days: 31 },
  period_b: { from: "2025-12-01", to: "2025-12-31", days: 31 },
  note_ar: "مقارنة بين فترتين متساويتين — القراءة فقط.",
  read_only: true,
};

const SUMMARY_ROW = {
  key: "revenue",
  label_ar: "إيرادات النشاط",
  period_a: "12345678.90",
  period_b: "9876543.21",
  change: "2469135.69",
  change_pct: "25.00",
  note_ar: "ارتفاع بسبب عقود جديدة",
};

const DETAIL_ROW = {
  section_key: "revenue",
  section_label: "الإيرادات",
  code: "4100",
  name: "إيرادات مبيعات السلع والخدمات التجارية للعملاء",
  period_a: "12345678.90",
  period_b: "9876543.21",
  change: "2469135.69",
  change_pct: "25.00",
};

const MOVEMENT_ROWS = [
  {
    date: "2026-12-02",
    partner_id: 1,
    partner_name: "شركة النيل للتجارة والتوريدات العمومية",
    partner_type: "customer",
    doc_type: "SALES_INVOICE",
    number: "INV-2026-000123",
    debit: "1234567.89",
    credit: "0.00",
    balance: "1234567.89",
    is_opening: false,
  },
  {
    date: "2026-12-09",
    partner_id: 1,
    partner_name: "شركة النيل للتجارة والتوريدات العمومية",
    partner_type: "customer",
    doc_type: "RECEIPT",
    number: "REC-2026-000045",
    debit: "0.00",
    credit: "234567.89",
    balance: "1000000.00",
    is_opening: false,
  },
  {
    date: "2026-12-15",
    partner_id: 2,
    partner_name: "مؤسسة الدلتا للمقاولات والتوريدات",
    partner_type: "supplier",
    doc_type: "PURCHASE_INVOICE",
    number: "PINV-2026-000088",
    debit: "0.00",
    credit: "987654.32",
    balance: "-987654.32",
    is_opening: false,
  },
];

const STOCK_ROWS = [
  {
    date: "2026-12-03",
    product_id: 1,
    product_name: "صنف تجريبي طويل الاسم لقياس التفاف النص في الجدول",
    warehouse_name: "المخزن الرئيسي — فرع طنطا",
    kind_label: "إذن استلام",
    source_id: "GRN-000123",
    direction: "in",
    quantity: "1234.500",
    balance_after: "5432.100",
  },
  {
    date: "2026-12-11",
    product_id: 1,
    product_name: "صنف تجريبي طويل الاسم لقياس التفاف النص في الجدول",
    warehouse_name: "المخزن الرئيسي — فرع طنطا",
    kind_label: "فاتورة مبيعات",
    source_id: "INV-000456",
    direction: "out",
    quantity: "234.250",
    balance_after: "5197.850",
  },
];

const FIXTURES: Array<{ match: RegExp; json: unknown }> = [
  { match: /\/reports\/period-comparison\//, json: { ...PERIODS, summary: [SUMMARY_ROW, { ...SUMMARY_ROW, key: "cogs", label_ar: "تكلفة المبيعات", change_pct: "-8.50" }], rows: [DETAIL_ROW, { ...DETAIL_ROW, code: "4200", name: "إيرادات خدمات الصيانة", change_pct: null }] } },
  {
    match: /\/reports\/partners-movements\//,
    json: {
      company: 1,
      date_from: "2026-12-01",
      date_to: "2026-12-31",
      partner_type: "all",
      rows: MOVEMENT_ROWS,
      totals: { debit: "1234567.89", credit: "1222222.21" },
      row_count: MOVEMENT_ROWS.length,
      partners_count: 2,
      doc_types: ["SALES_INVOICE", "RECEIPT", "PURCHASE_INVOICE"],
    },
  },
  {
    match: /\/reports\/working-capital\//,
    json: {
      as_of: "2026-12-23",
      compare_as_of: "2025-12-23",
      note_ar: "الأصول المتداولة ناقص الخصوم المتداولة — نفس تصنيفات الميزانية.",
      current_assets: "12345678.90",
      current_liabilities: "4567890.12",
      current_assets_label_ar: "إجمالي الأصول المتداولة",
      current_liabilities_label_ar: "إجمالي الخصوم المتداولة",
      working_capital: "7777788.78",
      prior_working_capital: "6543210.00",
      change: "1234578.78",
      current_ratio: "2.70",
      rows: [
        { side: "asset", side_ar: "أصول متداولة", code: "1100", name: "العملاء والمدينون", level: 1, amount: "9876543.21", prior_amount: "8765432.10", change: "1111111.11" },
        { side: "asset", side_ar: "أصول متداولة", code: "1110", name: "شيكات تحت التحصيل لدى البنوك", level: 2, amount: "1234567.89", prior_amount: "987654.32", change: "246913.57" },
        { side: "liability", side_ar: "خصوم متداولة", code: "2100", name: "الموردون والدائنون", level: 1, amount: "-4567890.12", prior_amount: "-3210987.65", change: "-1356902.47" },
      ],
    },
  },
  {
    match: /\/reports\/inventory-turnover\//,
    json: {
      date_from: "2026-12-01",
      date_to: "2026-12-31",
      period_days: 31,
      rows: [
        { product_id: 1, product_name: "صنف تجريبي طويل الاسم لقياس التفاف النص", sku: "SKU-000123", quantity_sold: "1234.500", cogs: "987654.32", opening_value: "1234567.89", closing_value: "2345678.90", average_value: "1790123.40", turnover: "3.45", days_on_hand: "105.8", reason_ar: "حركة بطيئة مقارنة بالفترة السابقة" },
        { product_id: 2, product_name: "صنف سريع الدوران", sku: "SKU-000124", quantity_sold: "9876.000", cogs: "456789.01", opening_value: "234567.89", closing_value: "123456.78", average_value: "179012.34", turnover: "12.10", days_on_hand: "30.2", reason_ar: null },
      ],
      item_totals: { cogs: "1444443.33", average_inventory: "1969135.74", turnover: "4.12", days_on_hand: "88.6" },
    },
  },
  {
    match: /\/partners\/customers\//,
    json: [
      { id: 1, name: "شركة النيل للتجارة والتوريدات العمومية", phone: "01000000001", email: "info@nile.example", opening_balance: "1234567.89", credit_limit: "5000000.00", discount_percent: "2.50", discount_fixed: "0.00", payment_term: 1, outstanding: "987654.32", credit_status: "ok" },
      { id: 2, name: "مؤسسة الدلتا للمقاولات", phone: "01000000002", email: "", opening_balance: "0.00", credit_limit: "0.00", discount_percent: "0.00", discount_fixed: "1500.00", payment_term: null, outstanding: "2345678.90", credit_status: "over" },
    ],
  },
  {
    match: /\/core\/companies\//,
    json: [
      { id: 1, name: "شركة النيل للتجارة والتوريدات", tax_number: "123-456-789", phone: "01000000001", email: "info@nile.example", address: "طنطا — الغربية", currency_code: "EGP", country: "EG" },
    ],
  },
  {
    match: /\/core\/branches\//,
    json: [
      { id: 1, name: "الفرع الرئيسي", is_main: true, phone: "01000000001", address: "طنطا" },
      { id: 2, name: "فرع القاهرة", is_main: false, phone: "01000000002", address: "مدينة نصر" },
    ],
  },
  {
    match: /\/accounting\/accounts\//,
    json: [
      { id: 1, code: "1", name_ar: "الأصول", kind: "ASSET", parent: null, is_active: true, is_postable: false, statement_class: "balance" },
      { id: 2, code: "1100", name_ar: "العملاء والمدينون", kind: "ASSET", parent: 1, is_active: true, is_postable: true, statement_class: "balance" },
      { id: 3, code: "1110", name_ar: "شيكات تحت التحصيل", kind: "ASSET", parent: 2, is_active: true, is_postable: true, statement_class: "balance" },
      { id: 4, code: "2", name_ar: "الخصوم", kind: "LIABILITY", parent: null, is_active: false, is_postable: false, statement_class: "balance" },
      { id: 5, code: "4100", name_ar: "إيرادات النشاط", kind: "REVENUE", parent: null, is_active: true, is_postable: true, statement_class: "income" },
    ],
  },
  {
    match: /\/core\/fiscal-years\//,
    json: [
      { id: 1, name: "٢٠٢٦", start_date: "2026-01-01", end_date: "2026-12-31", is_closed: false, closing_entry_number: null },
      { id: 2, name: "٢٠٢٥", start_date: "2025-01-01", end_date: "2025-12-31", is_closed: true, closing_entry_number: "JV-2025-000912" },
    ],
  },
  {
    match: /\/core\/periods\//,
    json: [
      { id: 1, name: "يناير ٢٠٢٦", start_date: "2026-01-01", end_date: "2026-01-31", is_closed: true },
      { id: 2, name: "فبراير ٢٠٢٦", start_date: "2026-02-01", end_date: "2026-02-28", is_closed: false },
    ],
  },
  {
    match: /\/reports\/stock-ledger\//,
    json: {
      rows: STOCK_ROWS,
      count: STOCK_ROWS.length,
      totals: { in_quantity: "1234.500", out_quantity: "234.250" },
      at_risk_count: 1,
      mismatches: [],
      valuation: [],
      cost_basis_ar: "التكلفة بطريقة المتوسط المرجح.",
    },
  },
];

const SCREENS: Array<{ name: string; route: string }> = [
  { name: "period-comparison", route: "/reports/period-comparison" },
  { name: "partners-movements", route: "/reports/partners-movements" },
  { name: "working-capital", route: "/reports/working-capital" },
  { name: "chart-of-accounts", route: "/accounting/accounts" },
  { name: "fiscal-years", route: "/accounting/fiscal-years" },
  { name: "companies", route: "/core/companies" },
  { name: "inventory-turnover", route: "/reports/inventory-turnover" },
  { name: "partners", route: "/partners" },
];

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

for (const screen of SCREENS) {
  for (const width of [1280, 1920]) {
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
        for (const fixture of FIXTURES) {
          if (fixture.match.test(url)) return route.fulfill({ json: fixture.json });
        }
        if (route.request().method() !== "GET") return route.fulfill({ json: { id: 1 } });
        return route.fulfill({ json: { count: 0, results: [], next: null, previous: null } });
      });

      await page.goto(screen.route, { waitUntil: "domcontentloaded" });
      await page.waitForTimeout(800);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      await page.screenshot({
        path: path.join(OUT, `${screen.name}-${width}.png`),
        fullPage: true,
      });
      test.info().annotations.push({ type: "overflow", description: `${overflow}px` });
    });
  }
}
