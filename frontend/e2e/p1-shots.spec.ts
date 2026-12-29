import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * صور مراجعة بصرية لشاشات الـP1 — لا تحقق بيانات، تلتقط فقط.
 *
 * الـAPI كله معترَض ببيانات واقعية (مبالغ وأسماء عربية طويلة، فاتورة خاسرة،
 * فرق تسوية، وطلب ملغى) لأن الغرض فحص التخطيط: عمود خارج الشاشة، تمرير أفقي،
 * رقم مقصوص، أو صف إجماليات مكسور. الصور في e2e/shots/.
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

const COMPANY = { id: 1, name: "شركة النيل للتجارة والتوريدات", tax_number: "123-456-789", currency_code: "EGP", country: "EG" };
const BRANCHES = [
  { id: 1, name: "الفرع الرئيسي", is_main: true },
  { id: 2, name: "فرع القاهرة", is_main: false },
];

// ---------- ١) ربحية الفواتير ----------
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

// ---------- ٢) الأعمار الموحدة ----------
const AR_ROWS = [
  {
    side: "customer",
    partner_id: 1,
    partner_name: "شركة النيل للتجارة والتوريدات العمومية",
    current: "1200.00",
    "1_30": "800.00",
    "31_60": "300.00",
    "61_90": "150.00",
    over_90: "90.00",
    total: "2540.00",
    advances: "0.00",
    net_total: "2540.00",
    overdue: "540.00",
  },
  {
    side: "customer",
    partner_id: 2,
    partner_name: "مؤسسة الدلتا للمقاولات",
    current: "400.00",
    "1_30": "0.00",
    "31_60": "0.00",
    "61_90": "0.00",
    over_90: "0.00",
    total: "400.00",
    advances: "100.00",
    net_total: "300.00",
    overdue: "0.00",
  },
];

const AP_ROWS = [
  {
    side: "supplier",
    partner_id: 9,
    partner_name: "مورد مواد البناء — الشركة العربية للتوريدات",
    current: "3000.00",
    "1_30": "1500.00",
    "31_60": "0.00",
    "61_90": "0.00",
    over_90: "0.00",
    total: "4500.00",
    advances: "0.00",
    net_total: "4500.00",
    overdue: "0.00",
  },
];

const AR_SETTLEMENT = {
  account_code: "1100",
  direction: "مدين",
  direction_key: "debit",
  rows_total: "2940.00",
  subledger_total: "2840.00",
  unallocated: "160.00",
  ledger_balance: "3000.00",
  ledger_debit_balance: "3000.00",
  basis: "أعمار الذمم المدينة (صافي بعد مقدمات العملاء)",
  note: "غير مُوزَّع 160.00 — رصيد 1100 في الدفتر يزيد عن الأعمار بقيد مباشر على الحساب بلا مستند",
  reconciled: false,
};

const AP_SETTLEMENT = {
  account_code: "2000",
  direction: "دائن",
  direction_key: "credit",
  rows_total: "4500.00",
  subledger_total: "4500.00",
  unallocated: "0.00",
  ledger_balance: "4500.00",
  ledger_debit_balance: "-4500.00",
  basis: "أعمار الموردين (صافي) + مستحق مقاولي الباطن الدفتري",
  note: "مطابق — لا فرق",
  reconciled: true,
};

const UNIFIED_AGING_PAYLOAD = {
  company: 1,
  as_of: "2026-12-27",
  bucket_keys: ["current", "1_30", "31_60", "61_90", "over_90"],
  rows: [...AR_ROWS, ...AP_ROWS],
  customers: AR_ROWS,
  suppliers: AP_ROWS,
  sides: [
    {
      key: "ar",
      title: "الذمم المدينة (العملاء)",
      account_code: "1100",
      rows: AR_ROWS,
      buckets: { current: "1600.00", "1_30": "800.00", "31_60": "300.00", "61_90": "150.00", over_90: "90.00" },
      total: "2940.00",
      advances: "100.00",
      net_total: "2840.00",
      overdue: "540.00",
      settlement: AR_SETTLEMENT,
    },
    {
      key: "ap",
      title: "الذمم الدائنة (الموردون)",
      account_code: "2000",
      rows: AP_ROWS,
      buckets: { current: "3000.00", "1_30": "1500.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00" },
      total: "4500.00",
      advances: "0.00",
      net_total: "4500.00",
      overdue: "0.00",
      settlement: AP_SETTLEMENT,
    },
  ],
  settlement: [AR_SETTLEMENT, AP_SETTLEMENT],
  unallocated_total: "160.00",
  patient_advances_used: null,
  subcontractor_2000: "450.00",
  branchless_opening_excluded: null,
};

// ---------- ٣) إهلاك الفترة ----------
const DEPRECIATION_PAYLOAD = {
  company: 1,
  date_from: "2026-12-01",
  date_to: "2026-12-31",
  rows: [
    {
      asset_id: 1,
      code: "FA-001",
      name: "سيارة نقل ثقيل — قلاب",
      category: "مركبات",
      acquisition_date: "2023-03-01",
      depreciation_start_date: "2023-04-01",
      cost: "850000.00",
      opening_accumulated: "340000.00",
      period_charge: "17708.33",
      closing_accumulated: "357708.33",
      net_book_value: "492291.67",
    },
    {
      asset_id: 2,
      code: "FA-002",
      name: "مبنى المخزن — فرع طنطا",
      category: "مباني",
      acquisition_date: "2021-01-01",
      depreciation_start_date: "2021-02-01",
      cost: "2400000.00",
      opening_accumulated: "200000.00",
      period_charge: "20000.00",
      closing_accumulated: "220000.00",
      net_book_value: "2180000.00",
    },
  ],
  totals: {
    cost: "3250000.00",
    opening_accumulated: "540000.00",
    period_charge: "37708.33",
    closing_accumulated: "577708.33",
    net_book_value: "2672291.67",
  },
  reconciliation: [
    {
      account_code: "1400",
      label: "تكلفة الأصول الثابتة",
      register_total: "3250000.00",
      ledger_balance: "3250000.00",
      difference: "0.00",
      basis: "مجموع تكلفة الأصول في السجل (الأصل + مكوناته النشطة)",
      note: "الفرق يعني أصلاً في الدفتر بلا سجل (أو سجلًا بلا قيد اقتناء)",
      reconciled: true,
    },
    {
      account_code: "1410",
      label: "مجمع إهلاك الأصول",
      register_total: "577708.33",
      ledger_balance: "579000.00",
      difference: "1291.67",
      basis: "مجموع أقساط الإهلاك المرحّلة حتى تاريخ التقرير (بلا وحدات مستبعدة)",
      note: "الفرق يعني إهلاكًا مرحّلًا يدويًا أو قيدًا مباشرًا على 1410",
      reconciled: false,
    },
  ],
  reconciled: false,
  difference_total: "1291.67",
};

// ---------- ٤) أعمار العهد والنثريات ----------
const CUSTODY_SETTLEMENT = {
  account_code: "1160",
  account_name: "عهد الموظفين",
  direction: "مدين",
  direction_key: "debit",
  rows_total: "3500.00",
  subledger_total: "3500.00",
  unallocated: "120.00",
  ledger_balance: "3620.00",
  basis: "المتبقي غير المسوَّى من كل عهدة قائمة حتى تاريخ التقرير",
  note: "غير مُوزَّع 120.00 — رصيد 1160 يزيد عن العهد بقيد مباشر على الحساب",
  reconciled: false,
};

const PETTY_SETTLEMENT = {
  account_code: "1020",
  account_name: "صندوق النثريات",
  direction: "مدين",
  direction_key: "debit",
  rows_total: "3750.00",
  subledger_total: "3750.00",
  unallocated: "0.00",
  ledger_balance: "3750.00",
  basis: "رصيد كل صندوق من مستنداته (تمويل + تعبئة − مصروفات ± فروق جرد وتسليم) حتى تاريخ التقرير",
  note: "مطابق — لا فرق",
  reconciled: true,
};

const CUSTODY_PETTY_PAYLOAD = {
  company: 1,
  as_of: "2026-12-27",
  bucket_keys: ["current", "1_30", "31_60", "61_90", "over_90"],
  buckets: [],
  rows: [],
  sides: [
    {
      key: "custody",
      title: "العهد (عهد الموظفين)",
      account_code: "1160",
      account_name: "عهد الموظفين",
      rows: [
        {
          side: "custody",
          document: 11,
          employee_code: "EMP-014",
          employee_id: 14,
          employee_name: "محمود عبد الرحمن السيد",
          purpose: "مصروفات نقل — رحلة الإسكندرية",
          treasury: "الخزينة الرئيسية",
          document_date: "2026-09-15",
          days: 103,
          amount: "6000.00",
          settled: "2500.00",
          bucket: "61_90",
          bucket_label: "من 61 إلى 90 يومًا",
          total: "3500.00",
          current: "0.00",
          "1_30": "0.00",
          "31_60": "0.00",
          "61_90": "3500.00",
          over_90: "0.00",
        },
      ],
      total: "3500.00",
      count: 1,
      settlement: CUSTODY_SETTLEMENT,
    },
    {
      key: "petty_cash",
      title: "النثريات (صناديق النثريات)",
      account_code: "1020",
      account_name: "صندوق النثريات",
      rows: [
        {
          side: "petty_cash",
          document: 5,
          code: "PC-01",
          name: "صندوق نثريات الفرع الرئيسي",
          custodian_id: 7,
          custodian_name: "سامي فتحي عبد الله",
          approved_amount: "10000.00",
          balance: "3750.00",
          consumed: "6250.00",
          document_date: "2026-11-20",
          days: 37,
          bucket: "31_60",
          bucket_label: "من 31 إلى 60 يومًا",
          total: "3750.00",
          current: "0.00",
          "1_30": "0.00",
          "31_60": "3750.00",
          "61_90": "0.00",
          over_90: "0.00",
        },
      ],
      total: "3750.00",
      count: 1,
      settlement: PETTY_SETTLEMENT,
    },
  ],
  settlement: [CUSTODY_SETTLEMENT, PETTY_SETTLEMENT],
  totals: { custody: "3500.00", petty_cash: "3750.00", all: "7250.00" },
  count: 2,
  unallocated_total: "120.00",
  custody_open_count: 1,
};

// ---------- ٥) تقرير نشاط المطعم ----------
const RESTAURANT_PAYLOAD = {
  date_from: "2026-12-01",
  date_to: "2026-12-27",
  branch: 1,
  basis: "ledger_dates",
  basis_note:
    "تاريخ كل سطر هو تاريخ حركته في الدفتر (قبض الخزينة للطلب، تاريخ المرتجع، تاريخ إلغاء الطلب المدفوع)، فمجموع التقرير يطابق إيراد وضريبة المطعم في الأستاذ لنفس الفترة.",
  cogs_computed: false,
  cost_note:
    "تكلفة البضاعة غير محتسبة: موديول المطعم لا يحتفظ بمخزون ولا وصفات، فلا يُرحَّل قيد تكلفة ولا يُعرض هامش. الأرقام هنا بيع وضريبة وتحصيل فقط.",
  days: [
    {
      date: "2026-12-26",
      orders: 14,
      subtotal: "9800.00",
      tax: "1372.00",
      total: "11172.00",
      returns: 1,
      returns_subtotal: "250.00",
      returns_tax: "35.00",
      returns_total: "285.00",
      cancelled: 1,
      cancelled_subtotal: "400.00",
      cancelled_tax: "56.00",
      cancelled_total: "456.00",
      net_orders: 13,
      net_subtotal: "9150.00",
      net_tax: "1281.00",
      net_total: "10431.00",
      average_ticket: "802.38",
    },
    {
      date: "2026-12-27",
      orders: 9,
      subtotal: "6200.00",
      tax: "868.00",
      total: "7068.00",
      returns: 0,
      returns_subtotal: "0.00",
      returns_tax: "0.00",
      returns_total: "0.00",
      cancelled: 0,
      cancelled_subtotal: "0.00",
      cancelled_tax: "0.00",
      cancelled_total: "0.00",
      net_orders: 9,
      net_subtotal: "6200.00",
      net_tax: "868.00",
      net_total: "7068.00",
      average_ticket: "688.89",
    },
  ],
  by_category: [
    { category: "مشويات", quantity: "42.000", subtotal: "6300.00", tax: "882.00", reduced_by: "" },
    { category: "مشروبات", quantity: "66.000", subtotal: "2850.00", tax: "399.00", reduced_by: "مرتجع" },
  ],
  totals: {
    subtotal: "16000.00",
    tax: "2240.00",
    total: "18240.00",
    returns_subtotal: "250.00",
    returns_tax: "35.00",
    returns_total: "285.00",
    net_subtotal: "15350.00",
    net_tax: "2149.00",
    net_total: "17499.00",
    orders: 23,
    returns: 1,
    cancelled: 1,
    net_orders: 22,
  },
  ledger: { revenue: "15350.00", vat: "2149.00", revenue_difference: "0.00", vat_difference: "0.00" },
  matches_ledger: true,
};

// ---------- ٦) ربحية النشاط ----------
const ACTIVITY_PAYLOAD = {
  company: 1,
  date_from: "2026-12-01",
  date_to: "2026-12-27",
  rows: [
    { activity: "retail", label: "التجزئة والمبيعات", revenue: "420000.00", direct_cost: "310000.00", gross_profit: "110000.00", margin_pct: "26.19" },
    { activity: "contracting", label: "المقاولات", revenue: "180000.00", direct_cost: "150000.00", gross_profit: "30000.00", margin_pct: "16.67" },
    { activity: "restaurant", label: "المطاعم", revenue: "15350.00", direct_cost: "0.00", gross_profit: "15350.00", margin_pct: "100.00" },
  ],
  totals: { revenue: "615350.00", direct_cost: "460000.00", gross_profit: "155350.00" },
  unallocated: {
    revenue: "0.00",
    direct_cost: "42000.00",
    net: "-42000.00",
    sources: [
      { source_type: "manual_journal", amount: "36000.00" },
      { source_type: "بلا مصدر", amount: "6000.00" },
    ],
  },
  income_statement_net: "113350.00",
  reconciliation: {
    activities_net: "155350.00",
    unallocated_net: "-42000.00",
    income_statement_net: "113350.00",
    difference: "0.00",
    reconciled: true,
    note: "مجموع الأنشطة + غير المُوزَّع = صافي قائمة الدخل. أي فرق يعني بندًا دخل القائمة بلا نوع مصدر معروف — يُراجع لا يُسوّى.",
  },
};

// ---------- ٧) الميزانية + لقطة بتاريخ ----------
const BALANCE_SHEET_PAYLOAD = {
  company: 1,
  as_of: "2026-12-27",
  // الأصول = الخصوم 2,100,000 + إجمالي حقوق الملكية 1,757,000 = 3,857,000
  assets: "3857000.00",
  liabilities: "2100000.00",
  equity: "1650000.00",
  net_income: "107000.00",
  total_equity: "1757000.00",
  balanced: true,
  difference: "0.00",
  statement_split: "classic",
  sections: [
    {
      key: "current_assets",
      label: "أصول متداولة",
      total: "1500000.00",
      lines: [
        { code: "1100", name: "العملاء والمدينون", debit: "0", credit: "0", balance: "900000.00", level: 1 },
        { code: "1200", name: "المخزون", debit: "0", credit: "0", balance: "600000.00", level: 1 },
      ],
    },
    {
      key: "non_current_assets",
      label: "أصول غير متداولة",
      total: "2357000.00",
      lines: [{ code: "1400", name: "الأصول الثابتة", debit: "0", credit: "0", balance: "2357000.00", level: 1 }],
    },
    {
      key: "current_liabilities",
      label: "خصوم متداولة",
      total: "2100000.00",
      lines: [{ code: "2000", name: "الموردون والدائنون", debit: "0", credit: "0", balance: "2100000.00", level: 1 }],
    },
    {
      key: "equity",
      label: "حقوق الملكية",
      total: "1650000.00",
      lines: [{ code: "3100", name: "رأس المال", debit: "0", credit: "0", balance: "1650000.00", level: 1 }],
    },
  ],
};

const SNAPSHOT_PAYLOAD = {
  company: 1,
  as_of: "2026-12-27",
  branch: 1,
  balance_sheet: {
    assets: "3857000.00",
    liabilities: "2100000.00",
    equity: "1650000.00",
    net_income: "107000.00",
    total_equity: "1757000.00",
    difference: "0.00",
    balanced: true,
  },
  trial_balance: { account_count: 48, debit_total: "9120000.00", credit_total: "9120000.00", balanced: true },
  receivables: {
    total: "2940.00",
    advances: "100.00",
    net_total: "2840.00",
    overdue: "540.00",
    buckets: { current: "1600.00", "1_30": "800.00", "31_60": "300.00", "61_90": "150.00", over_90: "90.00" },
  },
  payables: {
    total: "4500.00",
    advances: "0.00",
    net_total: "4500.00",
    overdue: "0.00",
    buckets: { current: "3000.00", "1_30": "1500.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00" },
  },
  inventory: { row_count: 126, value: "600000.00" },
  cash: "84500.00",
  read_only: true,
  generated_at: "2026-12-27T09:00:00+02:00",
};

const FIXTURES: Array<{ match: RegExp; json: unknown }> = [
  { match: /\/reports\/sales-by-invoice\//, json: INVOICE_PAYLOAD },
  { match: /\/reports\/unified-aging\//, json: UNIFIED_AGING_PAYLOAD },
  { match: /\/reports\/period-depreciation\//, json: DEPRECIATION_PAYLOAD },
  { match: /\/reports\/custody-petty-cash-aging\//, json: CUSTODY_PETTY_PAYLOAD },
  { match: /\/restaurant\/orders\/activity\//, json: RESTAURANT_PAYLOAD },
  { match: /\/reports\/activity-profitability\//, json: ACTIVITY_PAYLOAD },
  { match: /\/reports\/balance-sheet\//, json: BALANCE_SHEET_PAYLOAD },
  { match: /\/reports\/as-of-snapshot\//, json: SNAPSHOT_PAYLOAD },
  { match: /\/core\/companies\//, json: [COMPANY] },
  { match: /\/core\/branches\//, json: BRANCHES },
  { match: /\/printing\/company-header\//, json: { name: COMPANY.name, tax_number: COMPANY.tax_number, address: "طنطا — الغربية", phone: "0400000000", email: "" } },
];

async function boot(page: import("@playwright/test").Page, width: number) {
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
}

const SCREENS: Array<{ name: string; route: string; widths: number[]; payload?: unknown }> = [
  { name: "sales-by-invoice", route: "/reports/sales-by-invoice", widths: [1280, 390] },
  { name: "sales-by-invoice-no-cost", route: "/reports/sales-by-invoice", widths: [1280], payload: INVOICE_PAYLOAD_NO_COST },
  { name: "unified-aging", route: "/reports/unified-aging", widths: [1280, 390] },
  { name: "period-depreciation", route: "/reports/period-depreciation", widths: [1280, 390] },
  { name: "custody-petty-cash-aging", route: "/reports/custody-petty-cash-aging", widths: [1280, 390] },
  { name: "restaurant-activity", route: "/restaurant/reports/activity", widths: [1280, 390] },
  { name: "activity-profitability", route: "/reports/activity-profitability", widths: [1280, 390] },
];

test.beforeAll(() => {
  fs.mkdirSync(OUT, { recursive: true });
});

for (const screen of SCREENS) {
  for (const width of screen.widths) {
    test(`صورة ${screen.name} عند ${width}`, async ({ page }) => {
      await boot(page, width);
      if (screen.payload) {
        await page.route("**/api/reports/sales-by-invoice/**", async (route) => route.fulfill({ json: screen.payload }));
      }
      await page.goto(screen.route, { waitUntil: "domcontentloaded" });
      await expect(page.locator("table tbody tr").first()).toBeVisible();
      await page.waitForTimeout(300);

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, "تمرير أفقي").toBeLessThanOrEqual(1);

      await page.screenshot({ path: path.join(OUT, `${screen.name}-${width}.png`), fullPage: true });
    });
  }
}

test("صورة زرار لقطة بتاريخ وورقتها", async ({ page }) => {
  await boot(page, 1280);
  await page.setViewportSize({ width: 1280, height: 1900 });
  await page.goto("/reports/balance-sheet", { waitUntil: "domcontentloaded" });
  const button = page.getByRole("button", { name: "لقطة بتاريخ" });
  await expect(button).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, "as-of-snapshot-button-1280.png"), fullPage: true });

  await button.click();
  const dialog = page.getByRole("dialog").first();
  await expect(dialog).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT, "as-of-snapshot-sheet-1280.png"), fullPage: true });
});
