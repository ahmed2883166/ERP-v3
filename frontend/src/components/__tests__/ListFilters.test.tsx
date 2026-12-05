import { describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { ListFilters } from "../ListFilters";

describe("ListFilters", () => {
  it("يعرض البحث ويستدعي onSearchChange مع كل حرف", () => {
    const onSearchChange = vi.fn();
    render(
      <ListFilters
        search=""
        onSearchChange={onSearchChange}
        searchPlaceholder="ابحث عن فاتورة…"
      />,
    );
    const input = screen.getByPlaceholderText("ابحث عن فاتورة…");
    fireEvent.change(input, { target: { value: "أحمد" } });
    expect(onSearchChange).toHaveBeenCalledWith("أحمد");
  });

  it("يعرض شارات الحالة ويبدّلها", () => {
    const onStatusChange = vi.fn();
    render(
      <ListFilters
        search=""
        onSearchChange={() => {}}
        statusOptions={[
          { value: "DRAFT", label: "مسودة" },
          { value: "POSTED", label: "مرحّلة" },
        ]}
        status="DRAFT"
        onStatusChange={onStatusChange}
      />,
    );
    expect(screen.getByText("الكل")).toBeInTheDocument();
    expect(screen.getByText("مسودة")).toBeInTheDocument();
    fireEvent.click(screen.getByText("مرحّلة"));
    expect(onStatusChange).toHaveBeenCalledWith("POSTED");
  });

  it("يعرض حقلي التاريخ عند showDates ويعرض عدّاد النتائج", () => {
    const onDateFromChange = vi.fn();
    render(
      <ListFilters
        search=""
        onSearchChange={() => {}}
        showDates
        dateFrom="2026-01-01"
        dateTo=""
        onDateFromChange={onDateFromChange}
        onDateToChange={() => {}}
        count={7}
      />,
    );
    expect(screen.getByText("عدد النتائج: 7")).toBeInTheDocument();
    const from = screen.getByDisplayValue("2026-01-01");
    fireEvent.change(from, { target: { value: "2026-02-01" } });
    expect(onDateFromChange).toHaveBeenCalledWith("2026-02-01");
  });

  it("يعرض زر مسح الفلاتر فقط عند وجود فلتر نشط", () => {
    const onClear = vi.fn();
    const { rerender } = render(
      <ListFilters search="" onSearchChange={() => {}} onClear={onClear} />,
    );
    expect(screen.queryByText("مسح الفلاتر")).not.toBeInTheDocument();
    rerender(
      <ListFilters search="x" onSearchChange={() => {}} onClear={onClear} />,
    );
    fireEvent.click(screen.getByText("مسح الفلاتر"));
    expect(onClear).toHaveBeenCalledTimes(1);
  });
});
