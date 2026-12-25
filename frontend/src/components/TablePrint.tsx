// طباعة جدول معروض على الشاشة كما هو: يُنسخ محتوى الحاوية (جداوله
// وعناوينه) داخل ورقة الطباعة الموحّدة. الشاشات التي تبني جدولها في
// الصفحة (تقارير الأصول وغيرها) لا تحتاج إعادة بناء الأعمدة مرتين:
// نفس الجدول الذي يراه المستخدم هو ما يُطبع، بالبنود سطرًا سطرًا.
import { useState, type RefObject } from "react";
import { PrintPreview, type PrintDocType, type PrintPaper } from "./PrintPreview";

export function TablePrintPreview({
  source,
  docType,
  title,
  meta,
  paper = "a4",
  onClose,
}: {
  /** الحاوية التي تحيط بالجداول المعروضة. */
  source: RefObject<HTMLElement | null>;
  docType: PrintDocType;
  title: string;
  meta?: { label: string; value: string }[];
  paper?: PrintPaper;
  onClose: () => void;
}) {
  // المحتوى يُقرأ مرة عند الفتح: الطباعة لا تعيد جلب البيانات.
  const [html] = useState(() => source.current?.innerHTML ?? "");
  return (
    <PrintPreview docType={docType} paper={paper} title={title} meta={meta} onClose={onClose}>
      {html ? (
        <div className="print-cloned" dangerouslySetInnerHTML={{ __html: html }} />
      ) : (
        <p className="muted">لا توجد بيانات للطباعة.</p>
      )}
    </PrintPreview>
  );
}
