// تجميع قوائم التنقل في مجموعات قابلة للطي حسب النشاط —
// مستوحاة من تقسيم البرنامج القديم (لوحات: مشتريات / مبيعات / مخزون /
// خزينة / حسابات / تقارير / شركاء / إعدادات)، مع كتابة كل الكود هنا من جديد.
import type { MenuItem } from "./api";

/** المسارات الموجودة فعلًا في الواجهة — أي قائمة تشير لمسار غير موجود
 *  تُخفى بدل أن تفتح صفحة 404. */
export const KNOWN_ROUTES: ReadonlySet<string> = new Set([
  "/",
  "/me",
  "/modules",
  "/retail/products",
  "/retail/invoices",
  "/retail/pos",
  "/retail/stock",
  "/retail/quotations",
  "/retail/orders",
  "/retail/returns",
  "/retail/receipts",
  "/retail/customer-advances",
  "/retail/transfers",
  "/retail/adjustments",
  "/retail/delivery-notes",
  "/retail/stock-counts",
  "/retail/stock-movements",
  "/retail/batches",
  "/retail/nrv-assessments",
  "/price-lists",
  "/purchasing/orders",
  "/purchasing/rfqs",
  "/purchasing/goods-receipts",
  "/purchasing/branch-policies",
  "/reports/purchase-analytics",
  "/purchasing/invoices",
  "/purchasing/returns",
  "/purchasing/payments",
  "/purchasing/supplier-advances",
  "/reports/income-statement",
  "/reports/balance-sheet",
  "/reports/ar-aging",
  "/reports/ap-aging",
  "/reports/sales-by-product",
  "/reports/sales-by-customer",
  "/reports/sales-by-period",
  "/reports/stock",
  "/reports/income-statement-comparison",
  "/reports/balance-sheet-comparison",
  "/reports/trial-balance-comparison",
  "/reports/cash-flow",
  "/reports/equity-statement",
  "/reports/ratios",
  "/reports/payroll-tax",
  "/reports/social-insurance",
  "/reports/sales-tax",
  "/reports/general-ledger",
  "/reports/partner-statement",
  "/reports/analytical-expenses",
  "/cost-centers",
  "/accounting/accounts",
  "/accounting/journals",
  "/accounting/trial-balance",
  "/accounting/fiscal-years",
  "/accounting/opening-entry",
  "/currency",
  "/budgets",
  "/tax/vat-return",
  "/tax/withholding",
  "/tax/tax-codes",
  "/integrations/e-invoice",
  "/integrations/zakat",
  "/integrations/fingerprint",
  "/petty_cash",
  "/cash_commitments",
  "/procurement/requisitions",
  "/procurement/landed-costs",
  "/procurement/customer-refunds",
  "/procurement/supplier-refunds",
  "/procurement/service-acceptances",
  "/warehouses/warehouses",
  "/warehouses/transfers",
  "/approvals/requests",
  "/approvals/discount-policy",
  "/assets/movements",
  "/assets/physical-counts",
  "/audit-log",
  "/backup",
  "/assets/register",
  "/assets/depreciation",
  "/assets/reports",
  "/assets/insurance-claims",
  "/hr/employees",
  "/hr/attendance",
  "/hr/leave",
  "/hr/payroll",
  "/hr/payroll-components",
  "/hr/payslips",
  "/hr/rules",
  "/hr/settlements",
  "/hr/loans",
  "/hr/recruitment",
  "/hr/salary-increases",
  "/hr/end-of-service",
  "/hr/bonus-runs",
  "/hr/business-trips",
  "/hr/annual-ledger",
  "/treasury",
  "/reconciliation",
  "/cheques",
  "/alerts",
  "/custody",
  "/accruals",
  "/prepaid",
  "/import-export",
  "/partners",
  "/services/contracts",
  "/services/orders",
  "/services/reports",
  "/logistics/waybills",
  "/logistics/route-prices",
  "/logistics/owner-settlements",
  "/logistics/claims",
  "/logistics/vehicles",
  "/logistics/reports",
  "/logistics/shipments",
  "/logistics/trips",
  "/logistics/trip-profitability",
  "/medical/patients",
  "/medical/appointments",
  "/medical/visits",
  "/medical/invoices",
  "/medical/claims",
  "/contracting/projects",
  "/contracting/contracts",
  "/contracting/boq",
  "/contracting/subcontractors",
  "/contracting/sub-contracts",
  "/contracting/sub-payments",
  "/contracting/billings",
  "/contracting/material-issues",
  "/contracting/expenses",
  "/contracting/cost-report",
  "/restaurant/menu-items",
  "/restaurant/orders",
  "/permissions/roles",
  "/core/companies",
  "/users",
  "/email-log",
]);

/** الاسم العربي لكل موديول (يُستخدم في لوحة المستخدم وقوائم الصلاحيات). */
export const MODULE_LABELS: Record<string, string> = {
  core: "النواة",
  accounting: "الحسابات",
  currency: "العملات الأجنبية",
  budgets: "موازنات الشركة",
  tax: "الضرائب",
  audit: "سجل التدقيق",
  backup: "النسخ الاحتياطي والتصفير",
  treasury: "الخزينة والبنوك",
  reconciliation: "مطابقة البنك",
  cheques: "الشيكات الآجلة",
  alerts: "مركز التنبيهات",
  printing: "قوالب الطباعة",
  custody: "العهد",
  accruals: "المصروفات المستحقة والمقدمة",
  cost_centers: "مراكز التكلفة",
  import_export: "استيراد وتصدير Excel",
  assets: "الأصول الثابتة",
  partners: "الشركاء",
  retail: "المبيعات والمخزون",
  purchasing: "المشتريات",
  price_lists: "قوائم الأسعار",
  attachments: "المرفقات",
  petty_cash: "صندوق النثريات",
  cash_commitments: "الالتزامات النقدية المجدولة",
  procurement: "المشتريات الداخلية",
  warehouses: "المخازن ومواقع التخزين",
  approvals: "الاعتمادات المالية",
  notifications: "البريد الإلكتروني",
  reports: "التقارير",
  permissions: "الأدوار والصلاحيات",
  modules: "إدارة الموديولات",
  services: "الخدمات",
  logistics: "نقل البضائع",
  medical: "القطاع الطبي",
  contracting: "المقاولات",
  restaurant: "مطعم (مثال)",
  hr: "الموارد البشرية",
};

export interface NavGroupDef {
  key: string;
  label: string;
  test: (m: MenuItem) => boolean;
}

/** ترتيب المجموعات في القائمة الجانبية — المبيعات والمخزون منفصلان
 *  رغم أنهما من موديول retail نفسه، كما في البرنامج القديم. */
export const NAV_GROUP_DEFS: NavGroupDef[] = [
  {
    key: "sales",
    label: "المبيعات",
    test: (m) =>
      (m.module === "retail" &&
        [
          "/retail/products",
          "/retail/invoices",
          "/retail/quotations",
          "/retail/orders",
          "/retail/returns",
          "/retail/receipts",
          "/retail/customer-advances",
          "/retail/pos",
        ].includes(m.path)) ||
      m.module === "price_lists",
  },
  {
    key: "inventory",
    label: "المخزون",
    test: (m) =>
      m.module === "warehouses" ||
      [
        "/retail/stock",
        "/retail/transfers",
        "/retail/adjustments",
        "/retail/delivery-notes",
        "/retail/stock-counts",
        "/retail/stock-movements",
        "/retail/batches",
        "/retail/nrv-assessments",
      ].includes(m.path),
  },
  {
    key: "purchasing",
    label: "المشتريات",
    test: (m) => m.module === "purchasing" || m.module === "procurement",
  },
  {
    key: "alerts",
    label: "التنبيهات",
    test: (m) => m.module === "alerts",
  },
  {
    key: "treasury",
    label: "الخزينة والبنوك",
    test: (m) =>
      m.module === "treasury" ||
      m.module === "reconciliation" ||
      m.module === "cheques" ||
      m.module === "petty_cash" ||
      m.module === "cash_commitments",
  },
  {
    key: "expenses",
    label: "العهد والمصروفات",
    test: (m) =>
      m.module === "custody" || m.module === "accruals" || m.module === "cost_centers",
  },
  {
    key: "assets",
    label: "الأصول الثابتة",
    test: (m) => m.module === "assets",
  },
  {
    key: "accounting",
    label: "الحسابات",
    test: (m) =>
      m.module === "accounting" ||
      m.module === "currency" ||
      m.module === "budgets" ||
      m.module === "tax" ||
      m.module === "approvals",
  },
  {
    key: "audit",
    label: "الرقابة",
    test: (m) => m.module === "audit",
  },
  {
    key: "backup",
    label: "النسخ الاحتياطي",
    test: (m) => m.module === "backup",
  },
  {
    key: "hr",
    label: "الموارد البشرية",
    test: (m) => m.module === "hr",
  },
  {
    key: "partners",
    label: "الشركاء",
    test: (m) => m.module === "partners",
  },
  {
    key: "data",
    label: "البيانات",
    test: (m) => m.module === "import_export",
  },
  {
    key: "reports",
    label: "التقارير",
    test: (m) => m.module === "reports",
  },
  {
    key: "services",
    label: "الخدمات",
    test: (m) => m.module === "services",
  },
  {
    key: "logistics",
    label: "نقل البضائع",
    test: (m) => m.module === "logistics",
  },
  {
    key: "medical",
    label: "القطاع الطبي",
    test: (m) => m.module === "medical",
  },
  {
    key: "contracting",
    label: "المقاولات",
    test: (m) => m.module === "contracting",
  },
  {
    key: "restaurant",
    label: "مطعم (مثال)",
    test: (m) => m.module === "restaurant",
  },
  {
    key: "settings",
    label: "الإدارة",
    test: (m) =>
      m.module === "modules" ||
      m.module === "permissions" ||
      m.module === "core" ||
      m.module === "notifications",
  },
];

export interface NavGroup {
  key: string;
  label: string;
  items: MenuItem[];
}

/** يجمّع القوائم حسب NAV_GROUP_DEFS؛ لوحة التحكم ("/") خارج المجموعات
 *  لأنها رابط ثابت أعلى القائمة. أي عنصر لا يطابق تعريفًا يذهب لمجموعة "أخرى". */
export function groupMenus(menus: MenuItem[]): NavGroup[] {
  const groups: NavGroup[] = [];
  const used = new Set<string>();
  for (const def of NAV_GROUP_DEFS) {
    const items = menus.filter((m) => m.path !== "/" && def.test(m));
    if (items.length === 0) continue;
    groups.push({ key: def.key, label: def.label, items });
    for (const item of items) used.add(item.key);
  }
  const rest = menus.filter((m) => m.path !== "/" && !used.has(m.key));
  if (rest.length > 0) groups.push({ key: "other", label: "أخرى", items: rest });
  return groups;
}

function normalizeNavSearch(value: string): string {
  return value
    .trim()
    .toLocaleLowerCase("ar")
    .replace(/[\u064B-\u065F\u0670]/g, "")
    .replace(/[إأآ]/g, "ا")
    .replace(/ى/g, "ي")
    .replace(/ة/g, "ه");
}

/** بحث القائمة الجانبية داخل العناصر الظاهرة أصلًا بعد تصفية الصلاحيات.
 *  مطابقة اسم المجموعة تُظهر كل عناصرها، ومطابقة عنصر تُظهره وحده. */
export function filterNavGroups(groups: NavGroup[], query: string): NavGroup[] {
  const needle = normalizeNavSearch(query);
  if (!needle) return groups;
  return groups.flatMap((group) => {
    if (normalizeNavSearch(group.label).includes(needle)) return [group];
    const items = group.items.filter((item) =>
      normalizeNavSearch(item.label_ar).includes(needle),
    );
    return items.length > 0 ? [{ ...group, items }] : [];
  });
}

export function navSearchMatches(label: string, query: string): boolean {
  const needle = normalizeNavSearch(query);
  return !needle || normalizeNavSearch(label).includes(needle);
}

/** إخفاء عناصر القائمة التي لا يملك المستخدم صلاحية عرضها
 *  (نفس القاعدة التي كانت في App.tsx قبل التجميع). */
export function isMenuVisible(
  m: MenuItem,
  hasPerm: (code: string) => boolean,
): boolean {
  if (m.path === "/modules" || m.module === "modules")
    return hasPerm("core:manage") || hasPerm("modules:view");
  // صفحة المستخدمين للإدارة فقط (core:manage) — لا تظهر لغير المدير.
  if (m.key === "users") return hasPerm("core:manage");
  if (m.module) return hasPerm(`${m.module}:view`);
  return true;
}
