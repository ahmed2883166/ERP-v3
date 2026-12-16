// المستندات العادية تستخدم صلاحية الإنشاء الخاصة بموديولها.
// الاستثناءات تُطابق صلاحيات عملية الإنشاء في الخادم، لا مجرد اسم المسار.
export const CREATE_MODULE_BY_SEGMENT: Readonly<Record<string, string>> = {
  retail: "retail",
  purchasing: "purchasing",
  procurement: "procurement",
  "price-lists": "price_lists",
  accounting: "accounting",
  "cost-centers": "cost_centers",
  "petty_cash": "petty_cash",
  "cash_commitments": "cash_commitments",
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
};

const CREATE_PERMISSIONS_BY_PATH: Readonly<Record<string, readonly string[]>> = {
  "currency/new": ["currency:manage", "core:branch_all"],
  "tax/tax-codes/new": ["tax:manage", "core:branch_all"],
  "tax/vat-return/new": ["tax:manage", "core:branch_all"],
  "integrations/zakat/new": ["tax:manage"],
};

/** كل الصلاحيات المطلوبة للعملية؛ null تعني أن المسار غير معروف. */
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
