// تسميات عربية موحّدة للقيم الرمزية (enums) القادمة من الـAPI.
//
// كل قيمة إنجليزية تُعرض للمستخدم يجب أن تمر من هنا. أي جدول أو شارة
// تطبع القيمة الخام (asset / CASH / POSTED ...) عيب ترجمة، وليس اختيارًا.
// الاستخدام:
//   import { ACCOUNT_KIND_AR, PAYMENT_METHOD_AR, labelOf } from "../labels";
//   <td>{labelOf(ACCOUNT_KIND_AR, r.kind)}</td>
//
// القيمة غير المعروفة تُعاد كما هي بدل أن تختفي (حتى لا تصمت شاشة عن بيان).

export type LabelMap = Record<string, string>;

/** يعيد التسمية العربية للقيمة، أو القيمة نفسها إن لم تكن في الخريطة. */
export function labelOf(map: LabelMap, value: string | null | undefined, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  // قيمة غير معروفة: «—» بدل طبع القيمة الإنجليزية الخام في الواجهة
  // (معيار الجداول §5). من يحتاج القيمة الخام يمرّر fallback صريحًا.
  return map[value] ?? fallback;
}


/** تسمية حالة من خريطة الشاشة، بتطبيع حالة الأحرف، ثم خريطة حالات المستندات.
 *  القيمة غير المعروفة تعرض «—» ولا تُطبع خامًا بالإنجليزية أبدًا. */
export function labelOfStatus(map: LabelMap, value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const raw = String(value);
  return (
    map[raw] ??
    map[raw.toUpperCase()] ??
    map[raw.toLowerCase()] ??
    DOCUMENT_STATUS_AR[raw.toUpperCase()] ??
    "—"
  );
}

/** رقم المستند للعرض: الرقم الفعلي، وللمسودة «مسودة #<المعرّف>».
 *
 * المسودة بلا رقم في الخادم (الرقم يُمنح وقت الترحيل/التأكيد)، وعرض
 * خانة فارغة في جدول أو عنوان يبدو عطلًا لا مسودة — فالتسمية موحّدة هنا.
 */
export function docNumber(doc: { number?: string | null; id?: number | string | null } | null | undefined): string {
  if (!doc) return "—";
  const number = (doc.number ?? "").trim();
  if (number) return number;
  return doc.id === null || doc.id === undefined ? "مسودة" : `مسودة #${doc.id}`;
}

/** نوع الحساب في دليل الحسابات وميزان المراجعة. */
export const ACCOUNT_KIND_AR: LabelMap = {
  asset: "أصول",
  liability: "التزامات",
  equity: "حقوق ملكية",
  revenue: "إيرادات",
  expense: "مصروفات",
  ASSET: "أصول",
  LIABILITY: "التزامات",
  EQUITY: "حقوق ملكية",
  REVENUE: "إيرادات",
  EXPENSE: "مصروفات",
};

/** طريقة دفع الفاتورة. */
export const PAYMENT_METHOD_AR: LabelMap = {
  CASH: "نقدي",
  BANK: "بنك",
  CREDIT: "آجل",
  MIXED: "مختلط",
};

/** حالة المستند (فاتورة، أمر، بوليصة...). الشارات تستخدم نفس التسميات. */
export const DOCUMENT_STATUS_AR: LabelMap = {
  DRAFT: "مسودة",
  PENDING_APPROVAL: "بانتظار الاعتماد",
  APPROVED: "معتمدة",
  REJECTED: "مرفوضة",
  POSTED: "مرحّلة",
  REVERSED: "معكوسة",
  CANCELLED: "ملغاة",
  OPEN: "مفتوحة",
  CLOSED: "مغلقة",
  CONFIRMED: "مؤكدة",
  INVOICED: "مفوترة",
  EXPIRED: "منتهية",
  CONVERTED: "محوّلة",
  PARTIAL: "جزئي",
  PAID: "مسددة",
  UNPAID: "غير مسددة",
  SETTLED: "مسوّاة",
  DELIVERED: "مسلّمة",
  IN_TRANSIT: "في الطريق",
  ACTIVE: "نشط",
  INACTIVE: "غير نشط",
  SUSPENDED: "موقوف",
};

/** نوع الحركة في الخزينة. */
export const TREASURY_KIND_AR: LabelMap = {
  RECEIPT: "قبض",
  PAYMENT: "صرف",
  CASH: "نقدية",
  BANK: "بنك",
};

/** نوع المستند في التصدير والطباعة. */
export const DOC_TYPE_AR: LabelMap = {
  SALES_INVOICE: "فاتورة مبيعات",
  PURCHASE_INVOICE: "فاتورة مشتريات",
  QUOTATION: "عرض سعر",
  SALES_ORDER: "أمر بيع",
  PURCHASE_ORDER: "أمر شراء",
  DELIVERY_NOTE: "إذن تسليم",
  GOODS_RECEIPT: "إذن استلام",
  SALES_RETURN: "مرتجع مبيعات",
  PURCHASE_RETURN: "مرتجع مشتريات",
  RECEIPT_VOUCHER: "سند قبض",
  PAYMENT_VOUCHER: "سند صرف",
  JOURNAL_ENTRY: "قيد يومية",
  WAYBILL: "بوليصة شحن",
  PAYSLIP: "قسيمة راتب",
  STOCK_TRANSFER: "تحويل مخزون",
  STOCK_ADJUSTMENT: "تسوية مخزون",
  // أنواع تظهر في كشوف الحساب والحركات (طلبات الاعتماد والدفعات والتحصيلات)
  CUSTOMER_ADVANCE: "دفعة مقدمة عميل",
  SUPPLIER_ADVANCE: "دفعة مقدمة مورّد",
  CUSTOMER_RECEIPT: "تحصيل من عميل",
  SUPPLIER_PAYMENT: "سداد لمورّد",
  RECEIPT: "تحصيل",
  PAYMENT: "سداد",
  CHEQUE: "شيك",
  CHEQUE_COLLECTION: "تحصيل شيك",
  OPENING_ENTRY: "قيد افتتاحي",
  OPENING_BALANCE: "رصيد افتتاحي",
  CLOSING_ENTRY: "قيد إقفال",
  FX_REVALUATION: "إعادة تقييم عملة",
  ASSET_PURCHASE: "شراء أصل",
  DEPRECIATION: "إهلاك",
  STOCK_COUNT: "جرد مخزون",
  MANUAL: "قيد يدوي",
};

/**
 * اسم نوع مستند بالعربية — وأي نوع غير معروف يظهر «مستند آخر» بدل الكود
 * الخام (`CUSTOMER_ADVANCE`) الذي كان يظهر بشرطة سفلية ويكسر على سطرين.
 */
export function docTypeAr(code?: string | null): string {
  const key = String(code ?? "").trim();
  if (!key) return "—";
  return DOC_TYPE_AR[key] ?? "مستند آخر";
}

/** طريقة تقييم المخزون. */
export const COST_METHOD_AR: LabelMap = {
  FIFO: "الوارد أولًا يُصرف أولًا",
  AVG: "المتوسط المرجح",
  STD: "التكلفة المعيارية",
};


/** نوع صف الإيراد/المصروف في معاينة إقفال السنة.
 *
 *  الخادم يرسل نوع الحساب بحروف صغيرة ("revenue"/"expense")، وكانت
 *  المقارنة بحروف كبيرة تُظهر كل صفوف الإيراد «مصروف». */
export function plKindAr(kind?: string | null): string {
  return String(kind ?? "").toUpperCase() === "REVENUE" ? "إيراد" : "مصروف";
}
