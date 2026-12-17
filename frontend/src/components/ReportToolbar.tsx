// تولبار موحّد لكل التقارير: طباعة/PDF ثم تصدير Excel ثم CSV — في صف واحد
// فوق محتوى الكارت. القاعدة: مفيش أزرار طباعة أو تصدير جوه المحتوى نفسه،
// وكل التقارير بنفس الترتيب ده، فاللي اتعلمه في تقرير يلاقيه في التاني.
import type { ReactNode } from "react";
import { ReportExport, type ExportFormat } from "./ReportExport";

export function ReportToolbar({
  path,
  query,
  branch,
  disabled = false,
  onPrint,
  formats = ["xlsx", "csv"],
  children,
}: {
  /** مسار التقرير على الخادم (نفس مسار الشاشة) — للتصدير. */
  path: string;
  /** فلاتر الشاشة المطبَّقة بلا علامة ?. */
  query: string;
  branch?: string;
  /** يُعطّل كل أزرار التولبار قبل ظهور البيانات. */
  disabled?: boolean;
  /** عند تمريره يظهر زر الطباعة/PDF؛ بدون تمريره يظهر التصدير فقط. */
  onPrint?: () => void;
  formats?: ExportFormat[];
  /** أزرار إضافية خاصة بالتقرير (اختياري) — تظهر بعد التصدير. */
  children?: ReactNode;
}) {
  return (
    <div className="row-actions no-print report-toolbar" style={{ marginBottom: "0.75rem" }}>
      {onPrint && (
        <button
          type="button"
          className="btn btn-outline-secondary"
          disabled={disabled}
          onClick={onPrint}
        >
          طباعة / PDF
        </button>
      )}
      <ReportExport path={path} query={query} branch={branch} disabled={disabled} formats={formats} />
      {children}
    </div>
  );
}
