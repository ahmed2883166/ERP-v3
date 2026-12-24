// عرض التقرير على الشاشة بنفس سطور الورقة المطبوعة.
//
// الشاشة والورق يقرآن نفس المصفوفة (StatementRow[]) التي يبنيها
// components/statementRows من رد الخادم نفسه، فلا يُطبع بند أو رقم ليس
// أمام المستخدم على الشاشة — وهذا هو الشرط الذي طلبه أحمد.
import type { StatementColumn, StatementRow } from "./StatementSheet";

export function ScreenStatement({
  columns,
  rows,
  emptyText = "لا توجد بيانات في هذه الفترة.",
}: {
  columns: StatementColumn[];
  rows: StatementRow[];
  emptyText?: string;
}) {
  return (
    <div className="table-wrap">
      <table className="table screen-statement">
        <thead>
          <tr>
            {columns.map((column, index) => (
              <th key={`${column.label}-${index}`} className={column.numeric ? "num" : undefined}>
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr>
              <td colSpan={columns.length} className="muted">
                {emptyText}
              </td>
            </tr>
          )}
          {rows.map((row, index) => (
            <tr key={index} className={`screen-statement__${row.kind ?? "line"}`}>
              {row.cells.map((cell, cellIndex) => (
                <td
                  key={cellIndex}
                  className={cellIndex > 0 ? "num" : undefined}
                  style={
                    cellIndex === 0 && row.indent ? { paddingInlineStart: `${row.indent + 8}px` } : undefined
                  }
                >
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
