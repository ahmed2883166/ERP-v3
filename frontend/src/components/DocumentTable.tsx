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
}: {
  columns: DocumentTableColumn[];
  children: ReactNode;
  className?: string;
  label: string;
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
      </table>
    </div>
  );
}
