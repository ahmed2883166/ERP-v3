// المستندات العادية تستخدم صلاحية الإنشاء الخاصة بموديولها.
// الاستثناءات تُطابق صلاحيات عملية الإنشاء في الخادم، لا مجرد اسم المسار.
export const CREATE_MODULE_BY_SEGMENT: Readonly<Record<string, string>> = {
  retail: "retail",
  purchasing: "purchasing",
  procurement: "procurement",
  accounting: "accounting",
  "petty_cash": "petty_cash",
  warehouses: "warehouses",
  approvals: "approvals",
  assets: "assets",
  hr: "hr",
  treasury: "treasury",
  reconciliation: "reconciliation",
  cheques: "cheques",
  custody: "custody",
  accruals: "accruals",
  // «المصروفات المقدمة» شاشتها /prepaid لكن موديولها accruals في الخادم.
  prepaid: "accruals",
  partners: "partners",
  services: "services",
  logistics: "logistics",
  medical: "medical",
  contracting: "contracting",
  restaurant: "restaurant",
  permissions: "permissions",
  core: "core",
  "import-export": "import_export",
  // نشاط «استيراد وتصدير»: موديول foreigntrade — قسمه في المسار /foreigntrade.
  foreigntrade: "foreigntrade",
};

const CREATE_PERMISSIONS_BY_PATH: Readonly<Record<string, readonly string[]>> = {
  "price-lists/new": ["price_lists:create", "core:branch_all"],
  "cost-centers/new": ["cost_centers:create", "core:branch_all"],
  "cash_commitments/new": ["cash_commitments:create", "core:branch_all"],
  "purchasing/payments/new": ["purchasing:post"],
  "purchasing/supplier-advances/new": ["purchasing:post"],
  "contracting/retention-releases/new": ["contracting:post"],
  "contracting/penalty-settlements/new": ["contracting:post"],
  "contracting/expenses/new": ["contracting:post"],
  "contracting/sub-certificates/new": ["contracting:post"],
  "contracting/sub-payments/new": ["contracting:post"],
  "hr/settlements/new": ["hr:post"],
  "hr/insurance-settlements/new": ["hr:post"],
  "hr/job-grades/new": ["hr:create", "core:branch_all"],
  "hr/job-positions/new": ["hr:create", "core:branch_all"],
  "hr/payroll/new": ["hr:create", "core:branch_all"],
  "hr/rules/new": ["hr:create", "core:branch_all"],
  "treasury/movements/new": ["treasury:post"],
  "treasury/transfers/new": ["treasury:post"],
  "treasury/fx/new": ["treasury:post"],
  "accounting/journals/new": ["accounting:post"],
  "currency/new": ["currency:manage", "core:branch_all"],
  "tax/tax-codes/new": ["tax:manage", "core:branch_all"],
  "tax/vat-return/new": ["tax:manage", "core:branch_all"],
  "integrations/zakat/new": ["tax:manage"],
};

/** كل الصلاحيات المطلوبة للعملية؛ null تعني أن المسار غير معروف. */
/**
 * مسارات تُقبل فيها أكثر من صلاحية للإنشاء — بديل لا استبدال.
 *
 * إيصال عميل/دفعة مقدمة من عميل/مدفوعات وسلف الموردين صارت مستندات
 * مشتركة: تُنشأ بصلاحية موديولها الأصلي أو بصلاحية `partners`، لأن
 * الشاشة تخص كل شركة ولو بلا موديول تجارة/مشتريات.
 */
export const CREATE_ANY_PERMISSIONS_BY_PATH: Readonly<
  Record<string, readonly string[]>
> = {
  "retail/receipts/new": ["retail:create", "partners:create"],
  "retail/customer-advances/new": ["retail:create", "partners:create"],
  "purchasing/payments/new": ["purchasing:post", "partners:post"],
  "purchasing/supplier-advances/new": ["purchasing:post", "partners:post"],
};

/** صلاحيات إنشاء بديلة للمسار (يكفي واحدة منها)، أو null. */
export function createAnyPermsFor(path: string): readonly string[] | null {
  const clean = path.split(/[?#]/, 1)[0].replace(/^\/+|\/+$/g, "");
  return CREATE_ANY_PERMISSIONS_BY_PATH[clean] ?? null;
}

export function createPermsFor(path: string): readonly string[] | null {
  const clean = path.split(/[?#]/, 1)[0].replace(/^\/+|\/+$/g, "");
  if (Object.hasOwn(CREATE_PERMISSIONS_BY_PATH, clean)) return CREATE_PERMISSIONS_BY_PATH[clean];
  const segment = clean.split("/")[0];
  if (!Object.hasOwn(CREATE_MODULE_BY_SEGMENT, segment)) return null;
  return [`${CREATE_MODULE_BY_SEGMENT[segment]}:create`];
}

export function canCreateAt(path: string, hasPerm: (code: string) => boolean): boolean {
  return createPermsFor(path)?.every(hasPerm) ?? false;
}

/** هل المسار مسار إنشاء (…/new)؟ تُستخدم في الفحص الآلي وفي البوابة. */
export function isCreatePath(path: string): boolean {
  return /\/new\/?$/.test(String(path ?? "").split("?")[0]);
}
