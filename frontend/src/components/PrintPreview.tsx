// معاينة الطباعة المشتركة — قوالب ورق (كلاسيكي/عصري/مدمج) للفواتير والتقارير.
//
// اختيار القالب يُحفظ لكل نوع مستند ولكل شركة (printing.PrintTemplateSetting)
// ويُطبَّق عند فتح المعاينة التالية. الطباعة عبر نافذة طباعة المتصفح
// (window.print مع CSS طباعة يحصر المطبوع في منطقة المستند)، والـ PDF
// هو "حفظ كملف PDF" من نافذة الطباعة نفسها — نفس المعاينة التي يراها
// المستخدم هي ما يُطبع، بلا محرك عرض ثانٍ قد يختلف عنها.
import { useEffect, useState, type ReactNode } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  type PrintTemplate,
} from "../api";
import { useAuth } from "../auth";
import { ErrorBox } from "./ui";

export type PrintDocType =
  | "sales_invoice"
  | "purchase_invoice"
  | "trial_balance"
  | "income_statement"
  | "balance_sheet"
  | "general_ledger"
  | "partner_statement"
  | "ar_aging"
  | "ap_aging";

export const PRINT_DOC_TYPE_LABELS: Record<PrintDocType, string> = {
  sales_invoice: "فاتورة بيع",
  purchase_invoice: "فاتورة شراء",
  trial_balance: "ميزان المراجعة",
  income_statement: "قائمة الدخل",
  balance_sheet: "الميزانية العمومية",
  general_ledger: "دفتر الأستاذ العام",
  partner_statement: "كشف حساب عميل/مورد",
  ar_aging: "أعمار الذمم المدينة",
  ap_aging: "أعمار الذمم الدائنة",
};

interface PrintPreviewProps {
  docType: PrintDocType;
  /** عنوان المستند الظاهر في الترويسة، مثل "فاتورة بيع رقم INV-00001". */
  title: string;
  companyName?: string;
  /** سطور تعريف تحت الترويسة: التاريخ، العميل/المورد، الاستحقاق… */
  meta?: { label: string; value: string }[];
  /** كتلة الإجماليات أسفل الجدول (الإجمالي الفرعي، الخصم، الضريبة، الإجمالي). */
  totals?: { label: string; value: string; strong?: boolean }[];
  /** جدول المستند (نفس بيانات الصفحة). */
  children: ReactNode;
  onClose: () => void;
}

export function PrintPreview({
  docType,
  title,
  companyName,
  meta,
  totals,
  children,
  onClose,
}: PrintPreviewProps) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [templates, setTemplates] = useState<PrintTemplate[]>([]);
  const [template, setTemplate] = useState("classic");
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    if (!companyId) return;
    // جلبة واحدة: القوالب المتاحة + إعداد الشركة لكل نوع مستند.
    apiGet<{
      templates: PrintTemplate[];
      settings: Record<string, string>;
    }>(`/printing/print-templates/templates/?company=${companyId}`)
      .then((data) => {
        setTemplates(data.templates);
        const saved = data.settings?.[docType];
        if (saved) setTemplate(saved);
      })
      .catch(() => setTemplates([]));
  }, [companyId, docType]);

  const choose = async (key: string) => {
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

  const today = new Date().toLocaleDateString("ar-EG", {
    year: "numeric",
    month: "long",
    day: "numeric",
  });

  return (
    <div className="erp-modal-backdrop" onClick={onClose}>
      <div
        className="erp-modal print-modal"
        role="dialog"
        aria-label={`معاينة طباعة — ${title}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="erp-modal-head no-print">
          <div>
            <h2>معاينة الطباعة — {title}</h2>
            <p className="muted small">
              اختر شكل الورقة، ثم اطبع أو احفظها PDF (من نافذة الطباعة اختر
              «حفظ كملف PDF»).
            </p>
          </div>
          <button type="button" className="btn btn-sm btn-outline-secondary" onClick={onClose}>
            إغلاق ✕
          </button>
        </div>

        <div className="erp-modal-body no-print">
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
        <div className={`print-area print-${template}`} dir="rtl">
          <div className="print-head">
            <div className="print-company">{companyName || "شركتي"}</div>
            <div className="print-title">{title}</div>
            <div className="print-date">{today}</div>
          </div>
          {meta && meta.length > 0 && (
            <div className="print-meta">
              {meta.map((m) => (
                <div key={m.label} className="print-meta-row">
                  <span className="print-meta-label">{m.label}</span>
                  <span>{m.value}</span>
                </div>
              ))}
            </div>
          )}
          <div className="print-body">{children}</div>
          {totals && totals.length > 0 && (
            <div className="print-totals">
              {totals.map((t) => (
                <div key={t.label} className="print-total-row">
                  <span>{t.label}</span>
                  <strong>{t.value}</strong>
                </div>
              ))}
            </div>
          )}
          <div className="print-foot">
            <span>توقيع المحاسب: ______________</span>
            <span>توقيع المدير: ______________</span>
          </div>
          <div className="print-page-foot">
            {companyName || "شركتي"} — {title}
          </div>
        </div>
      </div>
    </div>
  );
}
