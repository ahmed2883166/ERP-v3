// بحث الجداول المحلي: تطبيع عربي، مطابقة أرقام، وفلترة الصفوف بلا فقد ترتيب.
import { describe, expect, it } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { TableSearch, filterRows, normalizeArabic, textMatches } from "../components/TableSearch";
import { DataTable } from "../components/ui";

describe("تطبيع النص العربي", () => {
  it("يتجاهل التشكيل والهمزات والتاء المربوطة والألف المقصورة", () => {
    expect(normalizeArabic("مُحَمَّد")).toBe("محمد");
    expect(normalizeArabic("أحمد")).toBe(normalizeArabic("احمد"));
    expect(normalizeArabic("إيصال")).toBe(normalizeArabic("ايصال"));
    expect(normalizeArabic("فاتورة")).toBe(normalizeArabic("فاتوره"));
    expect(normalizeArabic("مصطفى")).toBe(normalizeArabic("مصطفي"));
  });
});

describe("مطابقة نص البحث", () => {
  it("نص فارغ يطابق كل شيء", () => {
    expect(textMatches("أي نص", "")).toBe(true);
    expect(textMatches("أي نص", "   ")).toBe(true);
  });

  it("يبحث بجزء من الكلمة بلا تشكيل ولا همزة", () => {
    expect(textMatches("سند قبض من العميل", "قبض")).toBe(true);
    expect(textMatches("إيصال عميل", "ايصال")).toBe(true);
    expect(textMatches("فاتورة مشتريات", "مبيعات")).toBe(false);
  });

  it("الرقم يطابق داخل النص بفواصل وأرقام عربية", () => {
    expect(textMatches("1,234.00", "1234")).toBe(true);
    expect(textMatches("INV-1234", "1234")).toBe(true);
    expect(textMatches("١٢٣٤", "1234")).toBe(true);
    expect(textMatches("JE-0001", "2")).toBe(false);
  });

  it("يبحث بأرقام عربية في نص لاتيني والعكس", () => {
    expect(textMatches("JE-2026-0007", "٢٠٢٦")).toBe(true);
  });
});

describe("فلترة الصفوف", () => {
  const rows = [
    { id: 1, name: "أحمد علي", code: "C-1" },
    { id: 2, name: "محمد حسن", code: "C-2" },
    { id: 3, name: "إبراهيم", code: "C-3" },
  ];
  const textOf = (row: (typeof rows)[number]) => `${row.name} ${row.code}`;

  it("تحفظ ترتيب الصفوف الباقية", () => {
    const result = filterRows(rows, "ح", textOf);
    expect(result.map((row) => row.id)).toEqual([1, 2]);
  });

  it("البحث الممسوح يرجع كل الصفوف", () => {
    expect(filterRows(rows, "", textOf)).toHaveLength(3);
    expect(filterRows(rows, "   ", textOf)).toHaveLength(3);
  });

  it("لا نتيجة = قائمة فارغة لا خطأ", () => {
    expect(filterRows(rows, "غير موجود", textOf)).toEqual([]);
  });
});

describe("الجدول الموحّد: بحث محلي", () => {
  const columns = [
    { key: "code", header: "الكود" },
    { key: "name", header: "الاسم" },
    { key: "total", header: "الإجمالي", numeric: true },
  ];
  const rows = [
    { id: 1, code: "A-1", name: "صنف أول", total: 100 },
    { id: 2, code: "B-2", name: "صنف ثاني", total: 200 },
  ];

  it("خانة البحث تظهر افتراضيًا وتفلتر الصفوف فورًا", () => {
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} />);
    expect(screen.getByText("صنف أول")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("بحث في الجدول"), { target: { value: "ثاني" } });
    expect(screen.queryByText("صنف أول")).not.toBeInTheDocument();
    expect(screen.getByText("صنف ثاني")).toBeInTheDocument();
  });

  it("مسح البحث يرجع كل الصفوف", () => {
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} />);
    const box = screen.getByLabelText("بحث في الجدول");
    fireEvent.change(box, { target: { value: "ثاني" } });
    fireEvent.change(box, { target: { value: "" } });
    expect(screen.getByText("صنف أول")).toBeInTheDocument();
    expect(screen.getByText("صنف ثاني")).toBeInTheDocument();
  });

  it("صف الإجماليات يختفي أثناء البحث ويرجع بعد مسحه", () => {
    render(
      <DataTable
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        footer={<tr><td>الإجمالي</td><td /><td className="num">300.00</td></tr>}
      />,
    );
    expect(screen.getByText("300.00")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("بحث في الجدول"), { target: { value: "أول" } });
    expect(screen.queryByText("300.00")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("بحث في الجدول"), { target: { value: "" } });
    expect(screen.getByText("300.00")).toBeInTheDocument();
  });

  it("لا نتائج = رسالة واضحة بدل جدول فارغ صامت", () => {
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} />);
    fireEvent.change(screen.getByLabelText("بحث في الجدول"), { target: { value: "غير موجود" } });
    expect(screen.getByText("لا توجد صفوف مطابقة للبحث.")).toBeInTheDocument();
  });

  it("searchable={false} لا يعرض خانة بحث (لشاشة فيها بحث خادم أصلًا)", () => {
    render(<DataTable columns={columns} rows={rows} rowKey={(row) => row.id} searchable={false} />);
    expect(screen.queryByLabelText("بحث في الجدول")).not.toBeInTheDocument();
  });
});

describe("مكوّن خانة البحث", () => {
  it("يعرض عدد المعروض من الإجمالي وزر المسح", () => {
    let value = "أحمد";
    const { rerender } = render(
      <TableSearch value={value} onChange={(next) => (value = next)} shown={1} total={4} />,
    );
    expect(screen.getByText("1 من 4")).toBeInTheDocument();
    fireEvent.click(screen.getByText("مسح البحث"));
    rerender(<TableSearch value="" onChange={() => {}} shown={4} total={4} />);
    expect(screen.getByText("4 صف")).toBeInTheDocument();
  });
});
