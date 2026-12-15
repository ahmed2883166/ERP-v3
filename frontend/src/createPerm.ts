// صلاحية الإنشاء لكل مسار: أول قطعة في المسار تحدد الموديول.
//
// زر «+ جديد» كان يظهر لكل المستخدمين (73 من 82 رابطًا)، فيصل من لا يملك
// صلاحية الإنشاء إلى نموذج لا يُرسل أو إلى صفحة فارغة بلا تفسير. البوابة
// واحدة (CreateLink في components/ui.tsx) وتقرأ الصلاحية من هنا، فإضافة
// شاشة جديدة = سطر واحد في هذا الجدول.
//
// المفتاح: أول قطعة في المسار (بلا الشرطة الأولى). القيمة: كود الموديول في
// الخادم، والصلاحية المطلوبة هي `${code}:create`.
export const CREATE_MODULE_BY_SEGMENT: Readonly<Record<string, string>> = {
  retail: "retail",
  purchasing: "purchasing",
  procurement: "procurement",
  "price-lists": "price_lists",
  accounting: "accounting",
  "cost-centers": "cost_centers",
  currency: "currency",
  budgets: "budgets",
  tax: "tax",
  integrations: "integrations",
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
  reports: "reports",
};

/**
 * كود الصلاحية المطلوب لإنشاء مستند من مسار، أو null لمسار لا إنشاء فيه.
 * يُقرأ المسار بلا استعلام ولا شرطة نهائية، ثم أول قطعة فيه.
 */
export function createPermFor(path: string): string | null {
  const clean = String(path ?? "").split("?")[0].split("#")[0].replace(/^\/+/, "");
  const segment = clean.split("/")[0] ?? "";
  const module = CREATE_MODULE_BY_SEGMENT[segment];
  return module ? `${module}:create` : null;
}

/** هل المسار مسار إنشاء (…/new)؟ تُستخدم في الفحص الآلي وفي البوابة. */
export function isCreatePath(path: string): boolean {
  return /\/new\/?$/.test(String(path ?? "").split("?")[0]);
}
