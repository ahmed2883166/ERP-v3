// معاينة الطباعة المشتركة — قوالب ورق (كلاسيكي/عصري/مدمج) للمستندات والتقارير.
//
// اختيار القالب يُحفظ لكل نوع مستند ولكل شركة (printing.PrintTemplateSetting)
// ويُطبَّق عند فتح المعاينة التالية. الطباعة عبر نافذة طباعة المتصفح
// (window.print مع CSS طباعة يحصر المطبوع في منطقة المستند)، والـ PDF
// هو "حفظ كملف PDF" من نافذة الطباعة نفسها — نفس المعاينة التي يراها
// المستخدم هي ما يُطبع، بلا محرك عرض ثانٍ قد يختلف عنها.
//
// مساران للعرض:
// 1) document: ورقة يبنيها الخادم (printing/documents.py) — الترويسة
//    والفرع والعملة والمبلغ بالحروف ورمز QR للفاتورة الإلكترونية.
//    هذا ما تستخدمه مستندات التشغيل (عرض سعر، أوامر، سندات، شيكات…).
// 2) children/meta/totals: تقارير تُبنى في الصفحة نفسها كما كانت.
import { useEffect, useState, type ReactNode } from "react";
import { apiGet, apiPost, companyIdOf, type PrintTemplate } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { ErrorBox } from "./ui";
import { fmtDateDMY, todayISO } from "../dates";

export type PrintDocType =
  | "sales_invoice"
  | "purchase_invoice"
  | "sales_quotation"
  | "sales_order"
  | "purchase_order"
  | "goods_receipt"
  | "sales_return"
  | "purchase_return"
  | "customer_receipt"
  | "supplier_payment"
  | "cheque"
  | "subcontractor_certificate"
  | "waybill"
  | "owner_settlement"
  | "payslip"
  | "journal_entry"
  | "trial_balance"
  | "vat_return"
  | "insurance_wage_report"
  | "holiday_allowance_signature_sheet"
  | "income_statement"
  | "balance_sheet"
  | "equity_statement"
  | "assets_register"
  | "assets_depreciation"
  | "withholding_tax"
  | "budgets_report"
  | "logistics_report"
  | "services_report"
  | "project_cost_report"
  | "general_ledger"
  | "partner_statement"
  | "ar_aging"
  | "ap_aging"
  | "cash_flow"
  | "cash_flow_indirect"
  | "sales_tax"
  | "payroll_tax"
  | "employee_earnings"
  | "overtime_sheet"
  | "allowance_sheet"
  | "bonus_report"
  | "salary_increase_report"
  | "payroll_cycle_report"
  | "bonus_signature_sheet"
  | "salary_increase_signature_sheet"
  | "doctor_revenue"
  | "salary_increases"
  | "social_insurance"
  | "ratios"
  | "analytical_expenses"
  | "purchase_analytics"
  | "fx_reclass_review"
  | "purchase_price_variance"
  | "top_suppliers"
  | "subcontractor_payables"
  | "stock_ledger"
  | "dead_stock"
  | "inventory_turnover"
  | "cartrade_profitability"
  | "cartrade_installment_aging"
  | "cartrade_installment_due"
  | "cartrade_trade_ins"
  | "sales_by_invoice"
  | "unified_aging"
  | "period_depreciation"
  | "custody_petty_cash_aging"
  | "activity_profitability"
  | "restaurant_activity"
  | "as_of_snapshot"
  | "working_capital"
  | "period_comparison"
  | "patient_statement"
  | "project_profitability"
  | "subcontractor_statement"
  | "service_contract_profitability"
  | "owner_profitability"
  | "pre_close_board"
  | "audit_log";

export const PRINT_DOC_TYPE_LABELS: Record<PrintDocType, string> = {
  sales_invoice: "فاتورة بيع",
  purchase_invoice: "فاتورة شراء",
  sales_quotation: "عرض سعر",
  sales_order: "أمر بيع",
  purchase_order: "أمر شراء",
  goods_receipt: "إذن استلام",
  sales_return: "مردود بيع",
  purchase_return: "مردود شراء",
  customer_receipt: "سند قبض",
  supplier_payment: "سند صرف",
  cheque: "شيك",
  subcontractor_certificate: "مستخلص مقاول",
  waybill: "بوليصة نقل",
  owner_settlement: "تصفية صاحب عربية",
  payslip: "قسيمة راتب",
  journal_entry: "قيد يومية",
  trial_balance: "ميزان المراجعة",
  vat_return: "إقرار ضريبة القيمة المضافة",
  insurance_wage_report: "تقرير الأجر التأميني الجديد",
  holiday_allowance_signature_sheet: "كشف توقيع بدل العطلات",
  cash_flow: "قائمة التدفقات النقدية",
  cash_flow_indirect: "التدفقات النقدية — غير المباشرة",
  sales_tax: "تقرير ضريبة المبيعات والمشتريات",
  payroll_tax: "تقرير ضريبة كسب العمل",
  employee_earnings: "بيان استحقاقات الموظفين",
  overtime_sheet: "كشف الإضافي",
  allowance_sheet: "كشف الجمع",
  bonus_report: "تقرير المكافآت",
  salary_increase_report: "تقرير العلاوات",
  payroll_cycle_report: "تقرير دورة مرتبات مجمّع",
  bonus_signature_sheet: "كشف توقيعات المكافآت",
  salary_increase_signature_sheet: "كشف توقيعات العلاوات",
  doctor_revenue: "تقرير إيراد الأطباء",
  social_insurance: "تقرير التأمينات الاجتماعية",
  salary_increases: "تقرير العلاوات",
  ratios: "النسب المالية التحليلية",
  analytical_expenses: "تحليل المصروفات",
  purchase_analytics: "تحليلات المشتريات",
  fx_reclass_review: "مراجعة إعادة تصنيف فروق العملة",
  purchase_price_variance: "انحراف أسعار الشراء",
  top_suppliers: "أكبر الموردين إنفاقًا",
  subcontractor_payables: "التزامات مقاولي الباطن",
  stock_ledger: "دفتر حركة المخزون",
  dead_stock: "المخزون الراكد",
  inventory_turnover: "دوران المخزون",
  cartrade_profitability: "ربحية العربيات",
  cartrade_installment_aging: "أعمار أقساط العربيات",
  cartrade_installment_due: "أقساط العربيات المستحقة",
  cartrade_trade_ins: "مبادلات العربيات",
  patient_statement: "كشف حساب مريض",
  project_profitability: "ربحية المشاريع",
  subcontractor_statement: "كشف حساب مقاول باطن",
  service_contract_profitability: "ربحية العقود الخدمية",
  owner_profitability: "ربحية أصحاب العربيات",
  pre_close_board: "قبل ما تقفل السنة",
  audit_log: "سجل التدقيق",
  sales_by_invoice: "ربحية الفواتير",
  unified_aging: "أعمار موحدة — عملاء وموردون",
  period_depreciation: "إهلاك الفترة ومطابقة 1400/1410",
  custody_petty_cash_aging: "أعمار العهد والنثريات",
  activity_profitability: "ربحية النشاط الموحدة",
  restaurant_activity: "تقرير نشاط المطعم",
  as_of_snapshot: "لقطة بتاريخ",
  working_capital: "رأس المال العامل",
  period_comparison: "مقارنة فترة بفترة",
  income_statement: "قائمة الدخل",
  balance_sheet: "الميزانية العمومية",
  equity_statement: "قائمة التغيرات في حقوق الملكية",
  assets_register: "سجل الأصول الثابتة",
  assets_depreciation: "الإهلاك",
  withholding_tax: "تقرير خصم المنبع",
  budgets_report: "الموازنة: مخطط مقابل فعلي",
  logistics_report: "تقارير النقل",
  services_report: "تقارير الخدمات",
  project_cost_report: "تقارير تكلفة المشاريع",
  general_ledger: "دفتر الأستاذ العام",
  partner_statement: "كشف حساب عميل/مورد",
  ar_aging: "أعمار الذمم المدينة",
  ap_aging: "أعمار الذمم الدائنة",
};

/** ورقة مستند جاهزة من الخادم (GET /printing/documents/<النوع>/<المعرّف>/). */
export interface PrintDocument {
  doc_type: string;
  title: string;
  template: string;
  company: {
    name: string;
    name_en?: string;
    tax_number?: string;
    phone?: string;
    email?: string;
    address?: string;
    /** شعار الشركة كـdata URI (فارغ لو لا شعار). */
    logo?: string;
  };
  branch: { name: string; address?: string; phone?: string } | null;
  currency: { code: string; name_ar: string; symbol: string };
  meta: { label: string; value: string }[];
  columns: string[];
  /** عرض كل عمود بالنسبة المئوية (اختياري) — بنفس طول columns. */
  column_widths?: number[];
  /** فهارس أعمدة الأرقام: تُحاذى في عمود واحد بأرقام جدولية. */
  numeric_columns?: number[];
  rows: { cells: string[]; strong?: boolean }[];
  /** بنود الإضافة/الخصم المرنة المطبقة (فارغة/غائبة لغير فاتورة البيع). */
  charges?: PrintCharge[];
  totals: { label: string; value: string; strong?: boolean }[];
  amount_in_words: string;
  qr_svg?: string;
  qr_note?: string;
}

/** سطر بند إضافة/خصم على الورقة: الاسم والنوع والمبلغ والضريبة. */
export interface PrintCharge {
  name: string;
  kind: string;
  kind_label: string;
  /** نسبة التعريف وقت التطبيق («2») لبند نسبي، وفارغة لبند مقطوع. */
  percent?: string;
  /** المبلغ موقّعًا: موجب للإضافة، سالب للخصم — مجموع السطور = الإجمالي. */
  amount: string;
  tax_rate: string;
  tax_amount: string;
}

/** مقاس الورق المطبوع: A4 للتقرير والمستندات، A5 للمستندات الصغيرة، 80mm للكاشير. */
export type PrintPaper = "a4" | "a4-landscape" | "a5" | "roll80";

const PAPER_RULES: Record<PrintPaper, string> = {
  a4: "@page { size: A4 portrait; margin: 12mm; }",
  // تقارير عريضة (ميزان المراجعة): ٩ أعمدة تحتاج عرض الصفحة كاملًا.
  "a4-landscape": "@page { size: A4 landscape; margin: 10mm; }",
  a5: "@page { size: A5 portrait; margin: 8mm; }",
  // ارتفاع ثابت لأن Chrome لا يقبل size بعرض فقط؛ وعلى طابعة حرارية حقيقية
  // يقصّ السائق الورق على الطول الفعلي.
  roll80: "@page { size: 80mm 260mm; margin: 3mm; }",
};

interface PrintPreviewProps {
  docType: PrintDocType;
  /** مقاس الورق — الافتراضي A4. */
  paper?: PrintPaper;
  /** ورقة يبنيها الخادم — تُغني عن title/meta/totals/children. */
  document?: PrintDocument;
  /** عنوان المستند الظاهر في الترويسة، مثل "فاتورة بيع رقم INV-00001". */
  title: string;
  companyName?: string;
  /** سطور تعريف تحت الترويسة: التاريخ، العميل/المورد، الاستحقاق… */
  meta?: { label: string; value: string }[];
  /** كتلة الإجماليات أسفل الجدول (الإجمالي الفرعي، الخصم، الضريبة، الإجمالي). */
  totals?: { label: string; value: string; strong?: boolean }[];
  /** جدول المستند (نفس بيانات الصفحة). */
  children?: ReactNode;
  /** تاريخ الإعداد الظاهر في الترويسة (افتراضيًا اليوم بصيغة dd/mm/yyyy). */
  printDate?: string;
  /** اسم الفرع للتقارير (ورقة المستند تجيب فرعها من الخادم). غيابه = «كل الفروع». */
  branchName?: string;
  /** شريط خيارات الورقة (مستوى التفصيل/الأعمدة/التوقيعات) — يُخفى عند الطباعة. */
  optionsBar?: ReactNode;
  /** توقيعا المحاسب والمدير أسفل الورقة (افتراضيًا يظهران). */
  showSignatures?: boolean;
  onClose: () => void;
  /** اختيار قالب الورقة — يُخفى في صفحة عرض المستند الأصلي. */
  showTemplates?: boolean;
  /** ورقة تبني ترويستها وتذييلها بنفسها (قوائم المالية المرقّمة). */
  bare?: boolean;
}

/** يضبط @page للمقاس المطلوب وقت الطباعة، ويُزيله عند الإغلاق. */
export function usePaperRule(paper: PrintPaper) {
  useEffect(() => {
    const style = document.createElement("style");
    style.id = "print-paper-rule";
    style.textContent = PAPER_RULES[paper];
    document.head.appendChild(style);
    return () => {
      style.remove();
    };
  }, [paper]);
}

/** ترويسة الشركة (شعار + بيانات التواصل) لأي ورقة تطبع خارج PrintPreview. */
export function useCompanyHeader(enabled: boolean) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [header, setHeader] = useState<PrintDocument["company"] | null>(null);
  useEffect(() => {
    if (!enabled || !companyId) return;
    let active = true;
    apiGet<PrintDocument["company"]>(`/printing/company-header/?company=${companyId}`)
      .then((data) => {
        if (active) setHeader(data);
      })
      .catch(() => setHeader(null));
    return () => {
      active = false;
    };
  }, [enabled, companyId]);
  return header;
}

/** بيانات تواصل الشركة في الترويسة — كل حقل يظهر فقط لو معبّى. */
function PrintContact({ company }: { company: PrintDocument["company"] }) {
  // الأرقام ذات الشرطات (هاتف 040-333-4455، رقم ضريبي 123-456-789) تُعكس
  // داخل نص عربي إلا لو عُزلت كوحدة LTR — و<bdi dir="ltr"> يفعل ذلك.
  const items: { key: string; label: string; value: ReactNode }[] = [];
  if (company.tax_number) {
    items.push({ key: "tax", label: "الرقم الضريبي: ", value: <bdi dir="ltr">{company.tax_number}</bdi> });
  }
  if (company.phone) {
    items.push({ key: "phone", label: "ت: ", value: <bdi dir="ltr">{company.phone}</bdi> });
  }
  if (company.email) items.push({ key: "email", label: "", value: company.email });
  if (company.address) items.push({ key: "address", label: "", value: company.address });
  if (items.length === 0) return null;
  return (
    <span className="print-contact">
      {items.map((item) => (
        <span key={item.key}>
          {item.label}
          {item.value}
        </span>
      ))}
    </span>
  );
}

export function PrintPreview({
  docType,
  document,
  title,
  companyName,
  meta,
  totals,
  children,
  printDate,
  branchName,
  optionsBar,
  showSignatures = true,
  onClose,
  paper = "a4",
  showTemplates = true,
  bare = false,
}: PrintPreviewProps) {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canSaveTemplate = hasPerm("printing:manage");
  const companyId = companyIdOf(user);
  usePaperRule(paper);
  const [templates, setTemplates] = useState<PrintTemplate[]>([]);
  const [template, setTemplate] = useState(document?.template ?? "classic");
  const [saveError, setSaveError] = useState<string | null>(null);
  // ترويسة التقارير: الشعار وبيانات التواصل من الخادم (نفس ترويسة المستندات).
  const [header, setHeader] = useState<PrintDocument["company"] | null>(null);

  useEffect(() => {
    if (document || !companyId) return;
    let active = true;
    apiGet<PrintDocument["company"]>(`/printing/company-header/?company=${companyId}`)
      .then((data) => {
        if (active) setHeader(data);
      })
      .catch(() => setHeader(null));
    return () => {
      active = false;
    };
  }, [document, companyId]);

  const sheetTitle = document?.title ?? title;
  const sheetCompany = document?.company.name ?? companyName ?? header?.name;
  // اسم الشركة: من ورقة المستند، وإلا من الصفحة، وإلا من ترويسة التقارير
  // (كانت التقارير التي لا تمرّر companyName تطبع «شركتي» رغم وصول الاسم).
  const sheetBranch = document?.branch;
  // التقارير لا ترسل ورقة مستند، فكان الفرع يغيب عن ورقها بالكامل.
  const reportBranch = sheetBranch?.name ?? branchName ?? "كل الفروع";
  const sheetCurrency = document?.currency;
  const sheetMeta = document?.meta ?? meta;
  const sheetTotals = document?.totals ?? totals;
  // بنود الإضافة/الخصم: تظهر قسمًا مستقلًا بعد جدول الأصناف وقبل الإجماليات.
  const sheetCharges = document?.charges ?? [];
  const showChargeTax = sheetCharges.some((c) => c.tax_amount !== "0.00" || (c.tax_rate !== "" && c.tax_rate !== "0"));
  const showChargePercent = sheetCharges.some((c) => Boolean(c.percent));

  useEffect(() => {
    if (!companyId) return;
    // جلبة واحدة: القوالب المتاحة + إعداد الشركة لكل نوع مستند.
    apiGet<{
      templates: PrintTemplate[];
      settings: Record<string, string>;
    }>(`/printing/print-templates/templates/?company=${companyId}`)
      .then((data) => {
        setTemplates(data.templates ?? []);
        const saved = data.settings?.[docType];
        if (saved) setTemplate(saved);
      })
      .catch(() => setTemplates([]));
  }, [companyId, docType]);

  const choose = async (key: string) => {
    if (!canSaveTemplate) {
      setTemplate(key);
      setSaveError(null);
      return;
    }
    const label = templates.find((t) => t.key === key)?.name_ar ?? key;
    if (
      !window.confirm(
        `تطبيق قالب الطباعة «${label}» على هذا النوع من المستندات في الشركة؟ يُحفظ لكل الشركة ويمكن تغييره لاحقًا.`,
      )
    )
      return;
    setTemplate(key);
    if (!companyId) return;
    try {
      await apiPost(`/printing/print-templates/set-all/?company=${companyId}`, {
        settings: { [docType]: key },
      });
      setSaveError(null);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "تعذّر حفظ القالب");
    }
  };

  // صيغة موحّدة للتاريخ في المطبوعات: DD/MM/YYYY بأرقام لاتينية.
  // التاريخ المحلي لا UTC: بين منتصف الليل والثانية صباحًا بتوقيت القاهرة
  // يكون تاريخ UTC لا يزال أمس، فكان المطبوع يحمل تاريخ أمس (toISOString).
  const today = printDate ?? fmtDateDMY(todayISO());
  // ختم الوقت في الفوتر: تاريخ + ساعة الطباعة الفعلية (٢٤ ساعة).
  const printStamp = `${today.replace(/\//g, "-")}   ${new Date().toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })}`;

  return (
    <div className="erp-modal-backdrop" onClick={onClose}>
      <div
        className="erp-modal print-modal"
        role="dialog"
        aria-label={`معاينة طباعة — ${sheetTitle}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="erp-modal-head no-print">
          <div>
            <h2>معاينة الطباعة — {sheetTitle}</h2>
            <p className="muted small">
              اختر شكل الورقة، ثم اطبع أو احفظها PDF (من نافذة الطباعة اختر «حفظ كملف PDF»).
            </p>
          </div>
          <button type="button" className="btn btn-sm btn-outline-secondary" onClick={onClose}>
            إغلاق ✕
          </button>
        </div>

        <div className="erp-modal-body no-print">
          {showTemplates && (
          <div className="template-picks" role="radiogroup" aria-label="قالب الورقة">
            {(templates.length > 0
              ? templates
              : [
                  { key: "classic", name_ar: "كلاسيكي", description_ar: "رسمي بترويسة وتذييل" },
                  { key: "modern", name_ar: "عصري", description_ar: "بسيط بلا زخارف" },
                  { key: "compact", name_ar: "مدمج", description_ar: "جدول كثيف بخط صغير" },
                ]
            ).map((t) => (
              <button
                key={t.key}
                type="button"
                role="radio"
                aria-checked={template === t.key}
                className={`template-pick${template === t.key ? " selected" : ""}`}
                onClick={() => void choose(t.key)}
              >
                <span className={`template-mini template-mini-${t.key}`} aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                <span className="template-pick-name">{t.name_ar}</span>
                <span className="muted small">{t.description_ar}</span>
              </button>
            ))}
          </div>
          )}
          {optionsBar}
          <ErrorBox message={saveError} />
          <div className="erp-modal-actions">
            <button type="button" className="btn btn-primary" onClick={() => window.print()}>
              طباعة
            </button>
            <button
              type="button"
              className="btn btn-outline-secondary"
              onClick={() => window.print()}
              title="من نافذة الطباعة اختر «حفظ كملف PDF»"
            >
              طباعة / حفظ PDF
            </button>
          </div>
        </div>

        {/* منطقة المستند — الوحيدة التي تُطبع (انظر @media print في index.css). */}
        <div className={`print-area print-${template} paper-${paper}${bare ? " print-bare" : ""}`} dir="rtl">
          {bare ? children : (<>
          <div className="print-head">
            <div className="print-company">
              {(document?.company.logo ?? header?.logo) && (
                <img
                  className="print-logo"
                  src={(document?.company.logo ?? header?.logo) as string}
                  alt={`شعار ${sheetCompany ?? ""}`}
                />
              )}
              <span className="print-company-name">{sheetCompany || "شركتي"}</span>
              <span className="print-branch">فرع: {reportBranch}</span>
              {sheetBranch?.address && <span className="print-branch-address">{sheetBranch.address}</span>}
              {document ? <PrintContact company={document.company} /> : header ? <PrintContact company={header} /> : null}
            </div>
            <div className="print-title">{sheetTitle}</div>
            {document?.qr_svg && (
              <div className="print-qr">
                <img src={document.qr_svg} alt="رمز الفاتورة الإلكترونية" width={96} height={96} />
                <span>{document.qr_note ?? "رمز QR"}</span>
              </div>
            )}
          </div>
          {sheetCurrency?.code && (
            <div className="print-currency">
              العملة: {sheetCurrency.name_ar} ({sheetCurrency.code})
              {sheetCurrency.symbol ? ` — ${sheetCurrency.symbol}` : ""}
            </div>
          )}
          {sheetMeta && sheetMeta.length > 0 && (
            <div className="print-meta">
              {sheetMeta.map((m) => (
                <div key={m.label} className="print-meta-row">
                  <span className="print-meta-label">{m.label}</span>
                  <span>{m.value}</span>
                </div>
              ))}
            </div>
          )}
          <div className="print-body">
            {document ? (
              <table className={document.column_widths?.length ? "print-table-fixed" : undefined}>
                {document.column_widths?.length ? (
                  <colgroup>
                    {document.column_widths.map((width, index) => (
                      <col key={index} style={{ width: `${width}%` }} />
                    ))}
                  </colgroup>
                ) : null}
                <thead>
                  <tr>
                    {document.columns.map((column, index) => (
                      <th
                        key={column}
                        className={document.numeric_columns?.includes(index) ? "num" : undefined}
                      >
                        {column}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {document.rows.map((row, index) => (
                    <tr key={index} className={row.strong ? "print-row-strong" : undefined}>
                      {row.cells.map((cell, cellIndex) => (
                        <td
                          key={cellIndex}
                          className={document.numeric_columns?.includes(cellIndex) ? "num" : undefined}
                        >
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              children
            )}
          </div>
          {sheetCharges.length > 0 && (
            <div className="print-charges">
              <div className="print-charges-title">بنود الإضافات والخصومات</div>
              <table>
                <thead>
                  <tr>
                    <th>البند</th>
                    <th>النوع</th>
                    {showChargePercent && <th>النسبة</th>}
                    <th>المبلغ</th>
                    {showChargeTax && <th>الضريبة</th>}
                  </tr>
                </thead>
                <tbody>
                  {sheetCharges.map((charge, index) => (
                    <tr key={index}>
                      <td>{charge.name}</td>
                      <td>{charge.kind_label}</td>
                      {showChargePercent && <td>{charge.percent ? `${charge.percent}%` : "—"}</td>}
                      <td>
                        {/* المبلغ موقّع؛ عزل الرقم LTR يمنع انتقال «-» إلى آخر الرقم في سطر عربي. */}
                        <bdi dir="ltr">{charge.amount}</bdi>
                      </td>
                      {showChargeTax && (
                        <td>
                          <bdi dir="ltr">
                            {charge.tax_amount}
                            {charge.tax_rate !== "0" && charge.tax_rate !== "" ? ` (${charge.tax_rate}%)` : ""}
                          </bdi>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {sheetTotals && sheetTotals.length > 0 && (
            <div className="print-totals">
              {sheetTotals.map((t) => (
                <div key={t.label} className="print-total-row">
                  <span>{t.label}</span>
                  <strong>{t.value}</strong>
                </div>
              ))}
            </div>
          )}
          {document?.amount_in_words && (
            <div className="print-words">
              <span className="print-words-label">المبلغ بالحروف</span>
              <span>{document.amount_in_words}</span>
            </div>
          )}
          {showSignatures && (
            <div className="print-foot">
              <span>توقيع المحاسب: ______________</span>
              <span>توقيع المدير: ______________</span>
            </div>
          )}
          {/* فوتر الورقة: التاريخ والساعة بس (قاعدة أحمد ٨:١٨ م) — بيانات
              الشركة في الهيدر، ومفيش أي نص تاني هنا. */}
          <div className="print-page-foot">{printStamp}</div>
          </>)}
        </div>
      </div>
    </div>
  );
}
