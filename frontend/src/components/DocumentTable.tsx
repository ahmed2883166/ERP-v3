import type { ReactNode } from "react";

export interface DocumentTableColumn {
  key: string;
  label: string;
}

export function DocumentTable({
  columns,
  children,
  className = "",
  label,
  footer,
}: {
  columns: DocumentTableColumn[];
  children: ReactNode;
  className?: string;
  label: string;
  /** صف إجماليات في <tfoot> — مش صف بيانات، فحسابات «عدد الصفوف» ما تاخدهوش. */
  footer?: ReactNode;
}) {
  return (
    <div className="erp-data-table-wrap">
      <table className={`table erp-data-table ${className}`} aria-label={label}>
        <colgroup>
          {columns.map((column) => (
            <col key={column.key} className={`erp-table-col--${column.key}`} />
          ))}
        </colgroup>
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={`erp-table-head--${column.key}`}
              >
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
        {footer ? <tfoot>{footer}</tfoot> : null}
      </table>
    </div>
  );
}
