// DataTable المشترك: صف التفاصيل، الكلاس الإضافي، وخصائص الصف.
// هذه الواجهات الثلاث هي ما يجعل الشاشات تستغني عن كتابة <table> و<tr>
// بإيدها: صف تفاصيل للأعمدة الزايدة (بلا تمرير أفقي)، كلاس الشاشة الخاص،
// ونقر الصف لفتح المستند.
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { DataTable } from "../ui";

type Row = { id: number; name: string; total: number };

const rows: Row[] = [
  { id: 1, name: "صنف أول", total: 1250.5 },
  { id: 2, name: "صنف ثانٍ", total: 98000.75 },
];

const columns = [
  { key: "name", header: "الاسم", emphasis: "name" as const },
  { key: "total", header: "الإجمالي", numeric: true, render: (row: Row) => row.total.toFixed(2) },
];

describe("DataTable — صف التفاصيل والكلاسات", () => {
  it("يعرض صف تفاصيل بعرض الجدول كامل عند إرجاع محتوى", () => {
    render(
      <DataTable<Row>
        rows={rows}
        rowKey={(row) => row.id}
        columns={columns}
        searchable={false}
        renderDetailRow={(row) =>
          row.id === 2 ? <span>تفاصيل السجل {row.id}</span> : null
        }
      />,
    );
    const detail = screen.getByText("تفاصيل السجل 2").closest("tr")!;
    expect(detail.className).toContain("table-detail-row");
    expect(detail.querySelector("td")!.getAttribute("colspan")).toBe("2");
    // صف واحد فقط له تفاصيل
    expect(document.querySelectorAll(".table-detail-row")).toHaveLength(1);
  });

  it("لا يضيف صف تفاصيل حين تعيد الدالة null", () => {
    render(
      <DataTable<Row>
        rows={rows}
        rowKey={(row) => row.id}
        columns={columns}
        searchable={false}
        renderDetailRow={() => null}
      />,
    );
    expect(document.querySelectorAll(".table-detail-row")).toHaveLength(0);
  });

  it("tableClassName يضاف مع كلاسات الجدول الأساسية", () => {
    render(
      <DataTable<Row>
        rows={rows}
        rowKey={(row) => row.id}
        columns={columns}
        searchable={false}
        tableClassName="table--mobile-cards"
        dense
      />,
    );
    const table = screen.getByRole("table");
    expect(table.className).toContain("table");
    expect(table.className).toContain("table--dense");
    expect(table.className).toContain("table--mobile-cards");
  });

  it("rowProps تُدمج على الصف وتعمل (نقر الصف يفتح السجل)", () => {
    const onClick = vi.fn();
    render(
      <DataTable<Row>
        rows={rows}
        rowKey={(row) => row.id}
        columns={columns}
        searchable={false}
        rowProps={() => ({ onClick, style: { cursor: "pointer" } })}
      />,
    );
    fireEvent.click(screen.getByText("صنف أول"));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("الأعمدة الرقمية تحمل class num", () => {
    render(
      <DataTable<Row>
        rows={rows}
        rowKey={(row) => row.id}
        columns={columns}
        searchable={false}
      />,
    );
    const cell = screen.getByText("98000.75");
    expect(cell.className).toContain("num");
  });
});
