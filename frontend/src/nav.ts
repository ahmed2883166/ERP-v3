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
  "/retail/units",
  "/retail/invoices",
  "/retail/pos",
  "/retail/opening-stock",
  "/retail/quotations",
  "/retail/orders",
  "/retail/returns",
  "/retail/exchanges",
  "/purchasing/exchanges",
  "/retail/receipts",
  "/retail/customer-advances",
  "/retail/transfers",
  "/retail/adjustments",
  "/retail/delivery-notes",
  "/retail/stock-counts",
  "/retail/cost-layers",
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
  "/purchasing/exchanges",
  "/purchasing/payments",
  "/purchasing/supplier-advances",
  "/reports/income-statement",
  "/reports/balance-sheet",
  "/reports/medical-receivables-aging",
  "/reports/sales-analysis",
  "/reports/sales-by-product",
  "/reports/sales-by-customer",
  "/reports/sales-by-period",
  "/reports/sales-by-invoice",
  "/reports/unified-aging",
  "/reports/period-depreciation",
  "/reports/custody-petty-cash-aging",
  "/reports/activity-profitability",
  "/reports/stock",
  "/reports/batch-reconciliation",
  "/reports/income-statement-comparison",
  "/reports/balance-sheet-comparison",
  "/reports/cash-flow",
  "/reports/cash-flow-indirect",
  "/reports/equity-statement",
  "/reports/ratios",
  "/reports/working-capital",
  "/reports/period-comparison",
  "/reports/payroll-tax",
  "/reports/employee-earnings",
  "/reports/bonus-report",
  "/reports/overtime-sheet",
  "/reports/allowance-sheet",
  "/reports/salary-increase-report",
  "/reports/payroll-cycle-report",
  "/reports/insurance-wage-report",
  "/reports/signature-sheets",
  "/reports/social-insurance",
  "/reports/sales-tax",
  "/reports/general-ledger",
  "/reports/partners-movements",
  "/reports/statement",
  "/reports/control-account-gaps",
  "/reports/reorder-suggestions",
  "/reports/inventory-book-value-reconciliation",
  "/reports/analytical-expenses",
  "/reports/fx-reclass-review",
  "/reports/purchase-price-variance",
  "/reports/top-suppliers",
  "/reports/stock-ledger",
  "/reports/dead-stock",
  "/reports/inventory-turnover",
  "/reports/subcontractor-payables",
  "/reports/project-profitability",
  "/reports/service-contract-profitability",
  "/reports/owner-profitability",
  "/cost-centers",
  "/accounting/accounts",
  "/accounting/account-mapping",
  "/accounting/journals",
  "/accounting/recurring-journals",
  "/accounting/trial-balance",
  "/accounting/fiscal-years",
  "/accounting/pre-close",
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
  "/assets/insurance-claims",
  "/hr/employees",
  "/hr/departments",
  "/hr/job-grades",
  "/hr/job-positions",
  "/hr/leave-policy",
  "/hr/leave-provision",
  "/hr/eos-provision",
  "/hr/attendance",
  "/hr/leave",
  "/hr/payroll",
  "/hr/payroll-components",
  "/hr/payroll-components/assign",
  "/hr/insurance",
  "/hr/tax-settings",
  "/hr/payroll-settings",
  "/hr/payslips",
  "/hr/rules",
  "/hr/settlements",
  "/hr/insurance-settlements",
  "/hr/loans",
  "/hr/recruitment",
  "/hr/disciplinary",
  "/hr/salary-increases",
  "/reports/salary-increases",
  "/reports/doctor-revenue",
  "/contracting/penalty-settlements",
  "/hr/end-of-service",
  "/hr/bonus-runs",
  "/hr/holiday-allowances",
  "/hr/business-trips",
  "/treasury",
  "/treasury/daily-closing",
  "/reconciliation",
  "/cheques",
  "/alerts",
  "/custody",
  "/accruals",
  "/prepaid",
  "/prepaid/scenarios",
  "/import-export",
  "/partners",
  "/parties",
  // مسارات قديمة بقت تحويلات (App.tsx): معروفة عشان ما تتحسبش مسار مخفي.
  "/hr/annual-ledger",
  "/assets/reports",
  "/reports/ar-aging",
  "/reports/ap-aging",
  "/retail/salesman-commissions",
  "/retail/stock",
  "/retail/stock-movements",
  "/reports/trial-balance-comparison",
  "/contracting/cost-report",
  "/services/contracts",
  "/services/dues",
  "/services/orders",
  "/services/reports",
  "/logistics/waybills",
  "/logistics/route-prices",
  "/logistics/commission-types",
  "/foreigntrade/shipments",
  "/foreigntrade/shipments/new",
  "/foreigntrade/lcs",
  "/foreigntrade/lcs/new",
  "/foreigntrade/customs",
  "/foreigntrade/lc-margins",
  "/foreigntrade/cost-payments",
  "/foreigntrade/profitability",
  "/logistics/owner-settlements",
  "/logistics/claims",
  "/logistics/vehicles",
  "/logistics/reports",
  "/logistics/shipments",
  "/logistics/cities",
  "/logistics/owners",
  "/logistics/owners-aging",
  "/logistics/waybills/from-shipment",
  "/logistics/trips",
  "/logistics/trip-profitability",
  "/logistics/waybill-profit",
  "/logistics/shipper-collections",
  "/cartrade/vehicles",
  "/cartrade/purchases",
  "/cartrade/sales",
  "/cartrade/expenses",
  "/cartrade/reservations",
  "/cartrade/installments",
  "/cartrade/trade-ins",
  "/cartrade/profitability",
  "/medical/doctors",
  "/medical/patients",
  "/medical/appointments",
  "/medical/visits",
  "/medical/invoices",
  "/medical/claims",
  "/medical/packages",
  "/medical/patient-packages",
  "/medical/patient-advances",
  "/medical/insurance-opening-receivables",
  "/medical/claims-provisions",
  "/contracting/projects",
  "/contracting/contracts",
  "/contracting/boq",
  "/contracting/subcontractors",
  "/contracting/sub-contracts",
  "/contracting/sub-payments",
  "/contracting/retention-releases",
  "/contracting/sub-certificates",
  "/contracting/billings",
  "/contracting/billings/adjustments",
  "/contracting/material-issues",
  "/contracting/material-issue-returns",
  "/contracting/material-losses",
  "/contracting/resource-costs",
  "/contracting/expenses",
  "/restaurant/menu-items",
  "/restaurant/orders",
  "/restaurant/reports/activity",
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
  foreigntrade: "الاستيراد والتصدير",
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
  cartrade: "تجارة السيارات",
  medical: "القطاع الطبي",
  contracting: "المقاولات",
  restaurant: "مطعم",
  hr: "الموارد البشرية",
};

export interface NavGroupDef {
  key: string;
  label: string;
  /** مفتاح الأيقونة الموحّدة للقسم (تُرسم بـCSS mask). */
  icon?: string;
  test: (m: MenuItem) => boolean;
  /** مجموعات فرعية داخل المجموعة (تُعرض مطوية تحت اسمها). */
  children?: NavGroupDef[];
  /** ضمن الكتلة السفلية بعد الخط الفاصل (إدارة/رقابة/نسخ احتياطي). */
  bottom?: boolean;
}

/** ترتيب المجموعات في القائمة الجانبية — المبيعات والمخزون منفصلان
 *  رغم أنهما من موديول retail نفسه، كما في البرنامج القديم. */
/** ترتيب المجموعات في القائمة الجانبية:
 *  كتلة الشغل اليومي أولًا، ثم القوائم المالية والتقارير،
 *  ثم خط فاصل وكتلة أخيرة واحدة للتنبيهات والرقابة والنسخ الاحتياطي والإعدادات. */
/** مسارات التقارير اللي بتتجمع تحت تاب «التقارير» جوه موديولها.
 *
 *  قرار أحمد (٢٧ ديسمبر ٢٠٢٦): فى كل موديول التقارير تبقى فى تابة لوحدها،
 *  ومفيش تقرير متكرر في أكتر من مكان. التاب بيُبنى من نفس بيانات القوائم
 *  (`/api/modules/my-menus/`) — مجرد تجميع في القائمة، مش مسار جديد ولا
 *  صلاحية جديدة: نفس المسار ونفس الصلاحية اللي كانت.
 *
 *  التقرير اللي مالوش مكان في تاب موديول بيفضل في «القوائم المالية والتقارير»
 *  (التقارير الإدارية العليا اللي بتقرأ كل الموديولات مع بعض). */
export const REPORT_TAB_PATHS: Record<string, string[]> = {
  sales: [
    "/reports/sales-by-product",
    "/reports/sales-by-customer",
    "/reports/sales-by-period",
    "/reports/sales-by-invoice",
  ],
  purchasing: [
    "/reports/purchase-analytics",
    "/reports/purchase-price-variance",
    "/reports/top-suppliers",
  ],
  inventory: [
    "/reports/stock",
    "/reports/stock-ledger",
    "/reports/dead-stock",
    "/reports/inventory-turnover",
    "/reports/batch-reconciliation",
    "/reports/reorder-suggestions",
    "/reports/inventory-book-value-reconciliation",
  ],
  foreigntrade: ["/foreigntrade/profitability"],
  cartrade: ["/cartrade/profitability"],
  // إقرار القيمة المضافة شاشة مستند (/tax/vat-return/new) مش تقرير، فمكانه
  // جسم قسم «الضرائب» مش تاب التقارير (٢٧/١٢).
  taxes: ["/reports/sales-tax"],
  expenses: ["/reports/custody-petty-cash-aging"],
  hr: [
    "/hr/payslips",
    "/reports/payroll-tax",
    "/reports/social-insurance",
    "/reports/salary-increases",
    "/reports/bonus-report",
    "/reports/overtime-sheet",
    "/reports/allowance-sheet",
    "/reports/salary-increase-report",
    "/reports/payroll-cycle-report",
    "/reports/insurance-wage-report",
    "/reports/signature-sheets",
  ],
  contracting: [
    "/reports/project-profitability",
    "/reports/subcontractor-payables",
  ],
  // الإهلاك الشهري شاشة تشغيل (/assets/depreciation/run) مش تقرير، فمكانه
  // جسم قسم «الأصول الثابتة».
  assets: ["/reports/period-depreciation"],
  services: ["/services/reports", "/reports/service-contract-profitability"],
  logistics: [
    "/logistics/reports",
    "/logistics/trip-profitability",
    "/logistics/waybill-profit",
    "/logistics/owners-aging",
    "/logistics/shipper-collections",
    "/reports/owner-profitability",
  ],
  medical: ["/reports/medical-receivables-aging"],
  restaurant: ["/restaurant/reports/activity"],
  partners: ["/reports/statement", "/reports/partners-movements"],
};

/** تقارير تاب الموارد البشرية وحدها: دي تفضل في تاب موديولها وممنوع تتكرر
 *  في مجموعة «التقارير» العليا — تاب HR بيفقدهم لو المجموعة العليا سحبتهم
 *  (حارس hrOrgMenuGroup.test.ts). أما تقارير المخازن فمكانها «التقارير»
 *  العليا بطلب أحمد (٢٨/١٢: «تقارير المخازن فين — مش لاقيها»)، فمش داخلة
 *  في الاستثناء ده. */
const MODULE_REPORT_PATHS = new Set(REPORT_TAB_PATHS.hr);

/** تاب «التقارير» لمجموعة موديول — بيفضل أول تعريف فرعي، فبيلتقط تقاريره
 *  قبل أي تعريف تاني بالمسار (زي بنود المبيعات في قسم التشغيل). */
function reportsTabFor(def: NavGroupDef): NavGroupDef | null {
  const paths = REPORT_TAB_PATHS[def.key];
  if (!paths || paths.length === 0) return null;
  return {
    key: `${def.key}-reports`,
    label: "التقارير",
    test: (m) => paths.includes(m.path),
  };
}

/** يحقن تاب «التقارير» جوه كل مجموعة موديول عندها تقارير (بأي عمق). */
function withReportsTabs(defs: NavGroupDef[]): NavGroupDef[] {
  return defs.map((def) => {
    const children = def.children ? withReportsTabs(def.children) : undefined;
    const tab = reportsTabFor(def);
    const next: NavGroupDef = { ...def };
    if (children) next.children = children;
    // تاب «التقارير» آخر تاب في القسم — التقارير بره طريق العمل اليومي،
    // وده ترتيب البرامج المحاسبية: التشغيل أولًا ثم التقارير.
    if (tab) next.children = [...(children ?? []), tab];
    return next;
  });
}

/** القوائم المالية الأربعة: بند «القوائم المالية» في القائمة الجانبية
 *  بياخد المسارات دي وحدها، وأي تقرير تاني يبقى في «التقارير».
 *  قرار أحمد (٢٨ ديسمبر ٢٠٢٦): البندان منفصلان — مفيش قسم اسمه
 *  «القوائم المالية والتقارير» ولا بند «تقارير» جوّه قسم تقارير. */
export const FINANCIAL_STATEMENT_PATHS = [
  "/reports/balance-sheet",
  "/reports/income-statement",
  "/reports/cash-flow",
  "/reports/cash-flow-indirect",
  "/reports/equity-statement",
];

/** مسارات شاشات إعداد (لا شاشات تشغيلية): مكانها قسم «الإعدادات» في القائمة،
 *  لا مع شاشات الموارد البشرية. قرار أحمد ٢٨/١٢: «إعدادات المرتبات» بند واحد
 *  جواه تابات البنود والتأمينات والشرائح والقواعد. */
const SETTINGS_PATHS = ["/hr/payroll-settings"];

export const NAV_GROUP_DEFS: NavGroupDef[] = withReportsTabs([
  // البندان دول قبل مجموعات الموديولات: كل تقرير يتطابق مع أول مجموعة
  // تقبله، فلو جاءوا بعد المبيعات/المخزون كانت تابات تقارير الموديولات
  // سرقتهم وظهر التقرير في مكانين (قاعدة أحمد: مفيش تكرار).
  {
    key: "financials",
    label: "القوائم المالية",
    icon: "report",
    test: (m) => FINANCIAL_STATEMENT_PATHS.includes(m.path),
  },
  {
    key: "reports",
    label: "التقارير",
    icon: "report",
    // تقارير الموديولات تجي بmodule الموديول لا "reports" (تقارير المخزون
    // والمشتريات والأصول والمرتبات)، فكانت تغيب عن مجموعة «التقارير» رغم
    // إنها تقارير — المطابقة بالمسار كذلك (طلب أحمد: تقارير المخازن في
    // «التقارير»). وتقارير الموارد البشرية وحدها مستثناة: مكانها تاب HR. 
    test: (m) =>
      (m.module === "reports" || m.path.startsWith("/reports/")) &&
      !MODULE_REPORT_PATHS.has(m.path),
  },
  {
    key: "ops",
    label: "التشغيل اليومي",
    icon: "cart",
    test: () => false,
    children: [
      {
        key: "sales",
        label: "المبيعات",
        icon: "cart",
        test: (m) =>
          (m.module === "retail" &&
            [
              "/retail/products",
              "/retail/units",
              "/retail/invoices",
              "/retail/quotations",
              "/retail/orders",
              "/retail/returns",
              "/retail/exchanges",
              "/retail/receipts",
              "/retail/customer-advances",
              "/retail/pos",
            ].includes(m.path)) ||
          // مستندات العملاء (إيصالات/دفعات مقدمة/استرداد نقدي) تحت المبيعات
          // مش تحت «الشركاء»: الشاشة بتفتح من دورة البيع اليومية (٢٧/١٢).
          ["/retail/receipts", "/retail/customer-advances", "/procurement/customer-refunds"].includes(m.path) ||
          // تقارير المبيعات تبقى تحت قسم المبيعات، لا في قسم التقارير.
          [
            "/reports/sales-by-product",
            "/reports/sales-by-customer",
            "/reports/sales-by-period",
            "/reports/sales-by-invoice",
          ].includes(m.path) ||
          m.module === "price_lists",
      },
      {
        key: "purchasing",
        label: "المشتريات",
        icon: "box",
        test: (m) =>
          m.module === "purchasing" ||
          m.module === "procurement" ||
          // مستندات الموردين (مدفوعات/دفعات مقدمة/استرداد من مورد) تحت
          // المشتريات (٢٧/١٢). «استرداد نقدي للعملاء» مش هنا — مكانه المبيعات.
          ["/purchasing/payments", "/purchasing/supplier-advances", "/procurement/supplier-refunds"].includes(m.path) ||
          // تقارير المشتريات تحت قسم المشتريات.
          [
            "/reports/purchase-analytics",
            "/reports/purchase-price-variance",
            "/reports/top-suppliers",
          ].includes(m.path),
      },
      {
        key: "inventory",
        label: "المخازن",
        icon: "warehouse",
        test: (m) =>
          m.module === "warehouses" ||
          [
            "/retail/opening-stock",
            "/retail/transfers",
            "/retail/adjustments",
            "/retail/delivery-notes",
            "/retail/stock-counts",
            "/retail/cost-layers",
            "/retail/batches",
            "/retail/nrv-assessments",
            "/reports/stock",
            "/reports/stock-ledger",
            "/reports/dead-stock",
            "/reports/inventory-turnover",
            "/reports/batch-reconciliation",
            // تقارير مخزون كانت بلا شاشة (٢٧/١٢) — تحت تاب «التقارير» في المخازن.
            "/reports/reorder-suggestions",
            "/reports/inventory-book-value-reconciliation",
          ].includes(m.path),
      },
      {
        // نشاط الاستيراد والتصدير كان بلا تعريف مجموعة، فبنوده الأربعة
        // (الشحنات/الاعتمادات/الجمارك/الربحية) تسقط في قسم «أخرى» اليتيم.
        key: "foreigntrade",
        label: "الاستيراد والتصدير",
        test: (m) => m.module === "foreigntrade",
      },
      {
        // موديول العربيات كان له ست شاشات مسجّلة بلا مجموعة، فكانت تسقط في
        // قسم «أخرى» اليتيم آخر القائمة بدل قسم نشاطها.
        key: "cartrade",
        label: "العربيات",
        test: (m) => m.module === "cartrade",
      },
    ],
  },
  {
    key: "finance",
    label: "المالية",
    icon: "wallet",
    test: () => false,
    children: [
      {
        key: "accounting",
        label: "المحاسبة",
        icon: "book",
        test: (m) =>
          m.module === "accounting" ||
          m.module === "currency" ||
          m.module === "budgets" ||
          m.module === "approvals",
      },
      {
        key: "taxes",
        label: "الضرائب",
        icon: "percent",
        test: (m) =>
          m.module === "tax" ||
          [
            "/reports/sales-tax",
            // تكاملات الضرائب (الفاتورة الإلكترونية والزكاة) تحت قسم الضرائب.
            "/integrations/e-invoice",
            "/integrations/zakat",
          ].includes(m.path),
      },
      {
        key: "treasury",
        label: "النقدية والبنوك",
        icon: "bank",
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
        icon: "receipt",
        test: (m) =>
          m.module === "custody" || m.module === "accruals" || m.module === "cost_centers",
      },
    ],
  },
  {
    key: "hr",
    label: "الموارد البشرية",
    icon: "users",
    // تقريرا التأمينات وضريبة المرتبات يتبعان الموارد البشرية: بياناتهما
    // من المرتبات نفسها، لا من ضريبة المبيعات. أما «إعدادات المرتبات» فمكانها
    // قسم «الإعدادات» (قرار أحمد ٢٨/١٢).
    test: (m) =>
      (m.module === "hr" && !SETTINGS_PATHS.includes(m.path)) ||
      ["/reports/social-insurance", "/reports/payroll-tax", "/reports/employee-earnings"].includes(m.path),
    children: [
      {
        key: "hr-people",
        // اسم المجموعة الفرعية لا يكرر اسم أول بند تحتها («الموظفون»)
        label: "شؤون الموظفين",
        test: (m) => m.path === "/hr/employees",
      },
      {
        // الإدارات والدرجات والمسميات كانت ثلاثة بنود متفرقة تحت «شؤون
        // الموظفين»، فصارت مجموعة واحدة باسم «الهيكل التنظيمي». تجميع في
        // القائمة وحدها: المسارات والصلاحيات كما هي.
        key: "hr-org",
        label: "الهيكل التنظيمي",
        test: (m) =>
          ["/hr/departments", "/hr/job-grades", "/hr/job-positions"].includes(m.path),
      },
      {
        key: "hr-attendance",
        label: "الحضور والإجازات",
        // سياسة الإجازات انتقلت إلى «القواعد»: هي قاعدة حساب لا بند حضور.
        test: (m) => ["/hr/attendance", "/hr/leave", "/integrations/fingerprint"].includes(m.path),
      },
      {
        // مجموعة واحدة باسم أحمد، وجوّاها ثلاثة تابات: احتساب المرتبات ·
        // احتساب المكافآت · التقارير. أنواع المكافآت في «القواعد» مع باقي ما
        // يُبنى عليه الحساب.
        key: "hr-payroll",
        label: "احتساب المكافآت والمرتبات",
        test: () => false,
        children: [
          {
            key: "hr-payroll-run",
            label: "احتساب المرتبات",
            test: (m) => m.path === "/hr/payroll",
          },
          {
            key: "hr-bonus-run",
            label: "احتساب المكافآت",
            test: (m) => m.path === "/hr/bonus-runs",
          },
          {
            // جدول العطلات الرسمية ودورات بدل العطلات (قرار أحمد ٢٨/١٢).
            key: "hr-holiday-allowances",
            label: "العطلات الرسمية وبدل العطلات",
            test: (m) => m.path === "/hr/holiday-allowances",
          },
          {
            // قسائم الرواتب انتقلت لتاب «التقارير» العام للموارد البشرية؛
            // اللي بيفضل هنا تسويات نهاية الخدمة (شاشة إدخال، مش تقرير).
            key: "hr-payroll-reports",
            label: "نهاية الخدمة",
            test: (m) => m.path === "/hr/end-of-service",
          },
        ],
      },
      {
        // «القواعد»: السلف وسياسة الإجازات والعلاوات والجزاءات. أما قواعد
        // المرتبات وتعريف البنود وتطبيق بند فبقوا تابات في «إعدادات المرتبات»
        // (بند واحد في قسم الإعدادات، قرار أحمد ٢٨/١٢).
        key: "hr-rules",
        label: "القواعد",
        test: (m) =>
          [
            "/hr/loans",
            "/hr/leave-policy",
            // «العلاوات» = شاشة زيادات الرواتب.
            "/hr/salary-increases",
            "/hr/disciplinary",
          ].includes(m.path),
      },
      {
        // التسويات والتقريران الماليان للمرتبات: هنا لا في «المرتبات» ولا في
        // قسم الضرائب. تعريفات التأمين والضريبة نفسها بقت تابات في «إعدادات
        // المرتبات» (٢٨/١٢)، فما بقتش بنودًا هنا.
        key: "hr-insurance-tax",
        label: "التأمينات والضرائب",
        test: (m) =>
          [
            "/hr/insurance-settlements",
            "/hr/settlements",
            "/reports/social-insurance",
            "/reports/payroll-tax",
            "/reports/employee-earnings",
          ].includes(m.path),
      },
      {
        // مخصصات الإجازات ونهاية الخدمة التزامات مالية لا بنود حضور:
        // مجموعة مستقلة تحت الموارد البشرية بدل حشرها في «الحضور والإجازات».
        key: "hr-provisions",
        label: "المخصصات",
        test: (m) => ["/hr/leave-provision", "/hr/eos-provision"].includes(m.path),
      },
      {
        key: "hr-other",
        // بقية بنود الموارد البشرية وحدها — لا تبتلع بنود مجموعات أخرى.
        // اليوم: التوظيف ومهمات العمل (بنود منفردة، لا تستاهل مجموعة).
        label: "أخرى",
        test: (m) =>
          (m.module === "hr" && !SETTINGS_PATHS.includes(m.path)) ||
          ["/reports/social-insurance", "/reports/payroll-tax", "/reports/employee-earnings"].includes(m.path),
      },
    ],
  },
  {
    key: "projects",
    label: "المشروعات والأصول",
    icon: "building",
    test: () => false,
    children: [
      { key: "contracting", label: "المقاولات والمشاريع", test: (m) => m.module === "contracting" },
      { key: "assets", label: "الأصول الثابتة", test: (m) => m.module === "assets" },
      { key: "services", label: "الخدمات", test: (m) => m.module === "services" },
      { key: "logistics", label: "نقل البضائع", test: (m) => m.module === "logistics" },
      { key: "medical", label: "القطاع الطبي", test: (m) => m.module === "medical" },
      { key: "restaurant", label: "مطعم", test: (m) => m.module === "restaurant" },
    ],
  },
  {
    key: "partners",
    label: "الشركاء",
    icon: "report",
    test: () => false,
    children: [
      {
        key: "partners",
        label: "الشركاء",
        // مستندات العملاء والموردين انتقلت لأقسام التشغيل اليومي (٢٧/١٢)،
        // فقسم الشركاء بيفضل فيه ملفات العملاء والموردين وشروط السداد.
        test: (m) =>
          m.module === "partners" &&
          ![
            "/retail/receipts",
            "/retail/customer-advances",
            "/purchasing/payments",
            "/purchasing/supplier-advances",
          ].includes(m.path),
      },
    ],
  },
  {
    key: "admin",
    label: "الإدارة والإعدادات",
    icon: "settings",
    bottom: true,
    test: () => false,
    children: [
      { key: "alerts", label: "تنبيهات النظام", test: (m) => m.module === "alerts" },
      { key: "audit", label: "الرقابة", test: (m) => m.module === "audit" },
      { key: "backup", label: "النسخ والاسترجاع", test: (m) => m.module === "backup" },
      { key: "data", label: "البيانات", test: (m) => m.module === "import_export" },
      {
        key: "settings",
        label: "الإعدادات",
        test: (m) =>
          m.module === "modules" ||
          m.module === "permissions" ||
          m.module === "core" ||
          m.module === "notifications" ||
          // إعدادات المرتبات إعداد شركة، لا شاشة تشغيلية.
          SETTINGS_PATHS.includes(m.path),
      },
    ],
  },

]);

export interface NavGroup {
  key: string;
  label: string;
  items: MenuItem[];
  children?: NavGroup[];
  /** true للمجموعات التي تُعرض في الكتلة السفلية بعد الخط الفاصل. */
  bottom?: boolean;
}

/** كل بنود المجموعات، بما فيها بنود المجموعات الفرعية بأي عمق.
 *
 *  بحث Ctrl+K كان يقرأ `group.items` وحدها، وكل الأقسام الكبيرة صارت
 *  مجموعات فرعية (بنودها في `children`)، فكانت قائمة الشاشات في البحث
 *  العام تطلع فاضية لأي بند جوه مجموعة فرعية. */
export function flattenNavItems(groups: NavGroup[]): MenuItem[] {
  const out: MenuItem[] = [];
  for (const group of groups) {
    out.push(...group.items);
    if (group.children && group.children.length > 0) out.push(...flattenNavItems(group.children));
  }
  return out;
}

/** هل يطابق البند هذا التعريف أو أيًّا من تعريفات أبنائه (بأي عمق)؟ */
function matchesNavDef(def: NavGroupDef, menu: MenuItem): boolean {
  return def.test(menu) || (def.children ?? []).some((child) => matchesNavDef(child, menu));
}

/** يبني مجموعة (وأبناءها بأي عمق) من مرشّحيها؛ كل بند يدخل أول مجموعة
 *  فرعية تطابقه، وما لا يطابق أيًّا منها يبقى بندًا مباشرًا في المجموعة. */
function buildNavGroup(def: NavGroupDef, candidates: MenuItem[], taken: Set<string>): NavGroup {
  const children = def.children ?? [];
  // تاب «التقارير» بياخد بنوده الأول: تاب فرعي زي «التأمينات والضرائب» بيطابق
  // تقاريره هو كمان، فلو سبق التاب كان سرقهم منه. الترتيب ده للمطابقة بس —
  // العرض تحت بيرجّع تاب التقارير آخر تاب في القسم (ترتيب معتمد من صاحب البرنامج).
  const matchOrder = [
    ...children.filter((child) => child.key.endsWith("-reports")),
    ...children.filter((child) => !child.key.endsWith("-reports")),
  ];
  const built: NavGroup[] = [];
  for (const child of matchOrder) {
    const items = candidates.filter((m) => !taken.has(m.path) && matchesNavDef(child, m));
    if (items.length === 0) continue;
    built.push(buildNavGroup(child, items, taken));
  }
  const childGroups: NavGroup[] = [
    ...built.filter((group) => !group.key.endsWith("-reports")),
    ...built.filter((group) => group.key.endsWith("-reports")),
  ];
  const own = candidates.filter((m) => !taken.has(m.path));
  for (const item of own) taken.add(item.path);
  const group: NavGroup = { key: def.key, label: def.label, items: own };
  if (childGroups.length > 0) group.children = childGroups;
  if (def.bottom) group.bottom = true;
  return group;
}

/** يجمّع القوائم حسب NAV_GROUP_DEFS؛ لوحة التحكم ("/") خارج المجموعات
 *  لأنها رابط ثابت أعلى القائمة. أي عنصر لا يطابق تعريفًا يذهب لمجموعة "أخرى". */
/** مسارات مسجّلة في السجل لأغراض التوافق لكن لا تظهر في الشريط الجانبي:
 *  شاشتها اتشالت وبقت تابّات جوه شاشة تانية، والمسار القديم بيحوّل لها
 *  (App.tsx). تفضل في قوائم الشركة عشان الحراس والروابط القديمة. */
const HIDDEN_PATHS = new Set<string>(["/assets/reports"]);

export function groupMenus(menus: MenuItem[]): NavGroup[] {
  const groups: NavGroup[] = [];
  const used = new Set<string>();
  for (const def of NAV_GROUP_DEFS) {
    const candidates = menus.filter(
      (m) => m.path !== "/" && !HIDDEN_PATHS.has(m.path) && !used.has(m.path) && matchesNavDef(def, m),
    );
    if (candidates.length === 0) continue;
    const group = buildNavGroup(def, candidates, used);
    if (group.items.length === 0 && (group.children ?? []).length === 0) continue;
    groups.push(group);
  }
  const rest = menus.filter((m) => m.path !== "/" && !HIDDEN_PATHS.has(m.path) && !used.has(m.path));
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
function filterNavGroup(
  group: NavGroup,
  matches: (label: string) => boolean,
): NavGroup | null {
  if (matches(group.label)) return group;
  // البحث يشمل الوصف: «الشرائح» توصل لإعدادات ضريبة المرتبات ولو مش في اسمها.
  const items = group.items.filter(
    (item) => matches(item.label_ar) || (!!item.description_ar && matches(item.description_ar)),
  );
  const children = (group.children ?? [])
    .map((child) => filterNavGroup(child, matches))
    .filter((child): child is NavGroup => child !== null);
  if (items.length === 0 && children.length === 0) return null;
  // children تُضاف فقط عند وجودها حتى لا يتغير شكل النتيجة بلا داعٍ.
  return children.length > 0 ? { ...group, items, children } : { ...group, items };
}

export function filterNavGroups(groups: NavGroup[], query: string): NavGroup[] {
  const needle = normalizeNavSearch(query);
  if (!needle) return groups;
  const matches = (label: string) => normalizeNavSearch(label).includes(needle);
  return groups
    .map((group) => filterNavGroup(group, matches))
    .filter((group): group is NavGroup => group !== null);
}

/** مفاتيح المجموعات التي يجب فتحها للوصول إلى الصفحة الحالية (بأي عمق). */
export function openKeysForPath(groups: NavGroup[], pathname: string): string[] {
  const walk = (group: NavGroup, trail: string[]): string[] | null => {
    const keys = [...trail, group.key];
    if (group.items.some((item) => item.path === pathname)) return keys;
    for (const child of group.children ?? []) {
      const found = walk(child, keys);
      if (found) return found;
    }
    return null;
  };
  for (const group of groups) {
    const found = walk(group, []);
    if (found) return found;
  }
  return [];
}

export function navSearchMatches(label: string, query: string): boolean {
  const needle = normalizeNavSearch(query);
  return !needle || normalizeNavSearch(label).includes(needle);
}

/** إخفاء عناصر القائمة التي لا يملك المستخدم صلاحية عرضها
 *  (نفس القاعدة التي كانت في App.tsx قبل التجميع). */
/** موديول الشاشة من مسارها: أطول مسار في القوائم يطابق بداية المسار.

القوائم تأتي من /api/modules/my-menus/ وتحمل module لكل شاشة، فهي المصدر
الواحد لخريطة «مسار ← موديول» — تُستخدم لحارس المسارات المركزي في App.tsx
بدل تكرار الشرط في كل مسار. مسار غير موجود في القوائم يُرجع null.
*/
/**
 * موديولات الشاشة: المالك ثم بدائله (``modules_any``).
 *
 * مستندات العملاء والموردين تعيش في موديول الشراكات وتُقبل أيضًا بصلاحية
 * التجزئة/المشتريات — فالحارس المركزي يكفيه view على أي منها.
 */
export function modulesForPath(path: string, menus: MenuItem[]): string[] {
  const clean = path.replace(/\/+$/, "") || "/";
  let best: { len: number; modules: string[] } | null = null;
  for (const item of menus) {
    if (!item.module) continue;
    const menuPath = item.path.replace(/\/+$/, "") || "/";
    if (clean === menuPath || clean.startsWith(`${menuPath}/`)) {
      if (!best || menuPath.length > best.len) {
        best = { len: menuPath.length, modules: [item.module, ...(item.modules_any ?? [])] };
      }
    }
  }
  return best ? best.modules : [];
}

/** موديول غير مفعّل يخص هذا المسار — للتوجيه بدل شاشة فاضية ترد 403. */
export function inactiveModuleForPath(
  path: string,
  inactive: { path: string; module: string; label_ar?: string }[],
): { module: string; label_ar?: string } | null {
  const clean = path.replace(/\/+$/, "") || "/";
  let best: { len: number; module: string; label_ar?: string } | null = null;
  for (const item of inactive) {
    const menuPath = (item.path || "").replace(/\/+$/, "") || "/";
    if (clean === menuPath || clean.startsWith(`${menuPath}/`)) {
      if (!best || menuPath.length > best.len) {
        best = { len: menuPath.length, module: item.module, label_ar: item.label_ar };
      }
    }
  }
  return best ? { module: best.module, label_ar: best.label_ar } : null;
}

export function moduleForPath(path: string, menus: MenuItem[]): string | null {
  const clean = path.replace(/\/+$/, "") || "/";
  let best: { len: number; module: string } | null = null;
  for (const item of menus) {
    if (!item.module) continue;
    const menuPath = item.path.replace(/\/+$/, "") || "/";
    if (clean === menuPath || clean.startsWith(`${menuPath}/`)) {
      if (!best || menuPath.length > best.len) best = { len: menuPath.length, module: item.module };
    }
  }
  return best ? best.module : null;
}

// شاشات بيانات المرتبات: الخادم يشترط لها hr:view_payroll لا hr:view
// (hr/views.py: HR_PAYROLL_READ). القائمة والحارس المركزي يستخدمان نفس
// القاعدة، فلا يظهر بند يرد 403 ولا يُحجب مسار عن صاحبه (بند ١٠١).
// شاشات المرتبات تحتاج hr:view_payroll — و«إعدادات المرتبات» معاهم: بنود
// وشرائح وتأمينات المرتب مش حاجة لأي حد شايف موديول الموارد البشرية (٢٨/١٢).
const VIEW_PAYROLL_PATHS = ["/hr/payroll", "/hr/payslips", "/hr/rules", "/hr/payroll-settings"];

export function pathNeedsViewPayroll(path: string): boolean {
  const clean = path.replace(/\/+$/, "") || "/";
  return VIEW_PAYROLL_PATHS.some((p) => clean === p || clean.startsWith(`${p}/`));
}

export function isMenuVisible(
  m: MenuItem,
  hasPerm: (code: string) => boolean,
): boolean {
  if (m.path === "/modules" || m.module === "modules")
    return hasPerm("core:manage") || hasPerm("modules:view") || hasPerm("modules:manage");
  // صفحة المستخدمين للإدارة فقط (core:manage) — لا تظهر لغير المدير.
  if (m.key === "users") return hasPerm("core:manage");
  if (m.path === "/permissions/roles") return hasPerm("permissions:manage");
  if (pathNeedsViewPayroll(m.path)) return hasPerm("hr:view_payroll");
  if (m.module) {
    // يكفي view على الموديول المالك أو على أحد بدائله.
    return [m.module, ...(m.modules_any ?? [])].some((code) => hasPerm(`${code}:view`));
  }
  return true;
}

/**
 * بند ٩٧ (الباقي): هيكل تحميل الشريط الجانبي كان يظهر من جديد عند كل تغيّر
 * في كائن المستخدم، لأن أثر جلب القوائم يبدأ بـ`setMenusLoaded(false)`
 * ويعتمد على `user`. الهيكل مطلوب فقط عند تغيّر الشركة (قوائمها مختلفة)،
 * أما تحديث القوائم لنفس الشركة فيجري في الخلفية بلا وميض.
 */
export function shouldShowMenusSkeleton(
  previousCompanyId: number | null,
  companyId: number | null,
): boolean {
  if (companyId === null) return false;
  return previousCompanyId !== companyId;
}
