// ورقة طباعة تقارير موحّدة — نفس نمط إقرار الضريبة وميزان المراجعة:
// ترويسة الشركة والرقم الضريبي (من PrintPreview)، الفترة بالعربي،
// جدول أو أكثر بالأرقام، ثم التوقيعات، وتاريخ الإعداد بالعربي.
//
// الشاشة تبقى كما هي؛ هذا المكوّن للورق المطبوع فقط.

import { PrintPreview, type PrintDocType, type PrintPaper } from "./PrintPreview";
import { fmtDateArLong } from "../datesAr";
import { todayISO } from "../dates";

export interface ReportPrintSection {
  title?: string;
  columns: string[];
  rows: (string | number)[][];
  /** صف إجمالي يُعرض آخر الجدول بخط عريض. */
  totalRow?: (string | number)[];
  /** أعمدة رقمية تُحاذى لليسار (فهارس من 0). */
  numericFrom?: number;
}

export function ReportPrint({
  docType,
  title,
  period,
  note,
  sections,
  paper = "a4",
  onClose,
}: {
  docType: PrintDocType;
  title: string;
  /** الفترة بالعربي، مثل «1 نوفمبر 2026 ← 30 نوفمبر 2026». */
  period?: string;
  /** ملاحظة تُطبع تحت الجداول (شرح التقرير أو نطاقه). */
  note?: string;
  sections: ReportPrintSection[];
  paper?: PrintPaper;
  onClose: () => void;
}) {
  const meta = period ? [{ label: "الفترة", value: period }] : [];
  return (
    <PrintPreview
      docType={docType}
      paper={paper}
      title={title}
      printDate={fmtDateArLong(todayISO())}
      meta={meta}
      onClose={onClose}
    >
      {sections.map((section, index) => (
        <div key={`${section.title ?? "section"}-${index}`} style={{ marginBottom: "0.6rem" }}>
          {section.title && <h3 className="card-subtitle">{section.title}</h3>}
          <table className="table dense report-print-table">
            <thead>
              <tr>
                {section.columns.map((column, i) => (
                  <th
                    key={`${column}-${i}`}
                    className={[
                      i >= (section.numericFrom ?? 1) ? "num" : "",
                      i === 0 ? "report-print-serial" : "",
                      i === 1 ? "report-print-name" : "",
                    ].filter(Boolean).join(" ") || undefined}
                  >
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {section.rows.length === 0 && (
                <tr>
                  <td colSpan={section.columns.length}>لا توجد بيانات في هذه الفترة.</td>
                </tr>
              )}
              {section.rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, cellIndex) => (
                    <td
                      key={cellIndex}
                      className={[
                        cellIndex >= (section.numericFrom ?? 1) ? "num" : "",
                        cellIndex === 0 ? "report-print-serial" : "",
                        cellIndex === 1 ? "report-print-name" : "",
                      ].filter(Boolean).join(" ") || undefined}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
            {section.totalRow && (
              <tfoot>
                <tr>
                  {section.totalRow.map((cell, cellIndex) => (
                    <td
                      key={cellIndex}
                      className={cellIndex >= (section.numericFrom ?? 1) ? "num" : undefined}
                    >
                      <strong>{cell}</strong>
                    </td>
                  ))}
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      ))}
      {note && <p className="muted small">{note}</p>}
    </PrintPreview>
  );
}
