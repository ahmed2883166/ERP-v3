import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { apiGet, apiPost } from "../api";
import { usePermissions } from "../permissions";

export function PageHeader({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div className="page-header">
      <h1>{title}</h1>
      {subtitle && <p className="muted">{subtitle}</p>}
    </div>
  );
}

export function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="card">
      {title && <h2 className="card-title">{title}</h2>}
      {children}
    </section>
  );
}

/**
 * جدول موحّد على معيار البرنامج (انظر قسم «المعيار الموحد للجداول» في look.css).
 *
 * الاستخدام:
 *   <DataTable
 *     columns={[
 *       { key: "number", header: "الرقم" },
 *       { key: "total", header: "الإجمالي", numeric: true, render: (r) => fmtMoney(r.total) },
 *     ]}
 *     rows={rows}
 *     rowKey={(r) => r.id}
 *     footer={<tr><td>الإجمالي</td><td className="num">{fmtMoney(total)}</td></tr>}
 *   />
 *
 * - الأرقام: العمود numeric يضع className="num" على الخلية (محاذاة واحدة وأرقام جدولية).
 * - الفارغ: يُعرض «—» بدل خلية خالية.
 * - بلا صفوف: رسالة «لا توجد بيانات بعد.» بدل جدول فارغ.
 */
export interface DataTableColumn<T> {
  /** مفتاح فريد للعمود (يُستخدم في key). */
  key: string;
  /** عنوان العمود — يلتف على سطرين كحد أقصى. */
  header: string;
  /** خلية رقمية: يُضاف عليها className="num" (كل مبلغ عبر fmtMoney). */
  numeric?: boolean;
  /** تاريخ YYYY-MM-DD: بلا لف. */
  date?: boolean;
  render?: (row: T) => ReactNode;
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  footer,
  emptyLabel = "لا توجد بيانات بعد.",
}: {
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string | number;
  footer?: ReactNode;
  emptyLabel?: string;
}) {
  if (rows.length === 0) {
    return (
      <div className="table-wrap">
        <p className="table-empty">{emptyLabel}</p>
      </div>
    );
  }
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} className={column.numeric ? "num" : column.date ? "date" : undefined}>
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={rowKey(row, index)}>
              {columns.map((column) => (
                <td key={column.key} className={column.numeric ? "num" : column.date ? "date" : undefined}>
                  {column.render
                    ? column.render(row)
                    : (((row as Record<string, unknown>)[column.key] as ReactNode) ?? "—")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        {footer && <tfoot>{footer}</tfoot>}
      </table>
    </div>
  );
}
