import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
  };
});

import { apiGet } from "../../api";
import { DocumentHistoryPanel } from "../DocumentHistory";

const mockedGet = vi.mocked(apiGet);

beforeEach(() => {
  mockedGet.mockReset();
});

describe("DocumentHistoryPanel — سجل المستند", () => {
  it("يعرض العملية والمستخدم والتاريخ والتعديلات بالقديم والجديد", async () => {
    mockedGet.mockResolvedValue([
      {
        id: 1,
        action: "update",
        action_label: "تعديل",
        resource_type: "purchase_order",
        user_name: "أحمد",
        user_initial: "أ",
        created_at: "2026-12-13T10:30:00+02:00",
        // التغييرات في مستوى الحدث لا داخل details: السجل بقى جدولًا
        // «عملية واحدة = سطر واحد» والتفاصيل تُبنى من entry.changes.
        changes: [{ field: "total", label: "الإجمالي", old: "100.00", new: "120.00" }],
        details: {},
      },
    ] as never);

    render(<DocumentHistoryPanel endpoint="/purchasing/orders/7/history/" />);

    // الصف نفسه (لا الخلية): التاريخ · العملية · المستخدم · التفاصيل.
    const operation = await screen.findByText(/تعديل/);
    const row = operation.closest("tr");
    expect(row).not.toBeNull();
    const rowText = (row?.textContent ?? "").replace(/\s+/g, " ");
    expect(rowText).toContain("13/12/2026 10:30");
    expect(rowText).toContain("تعديل");
    expect(rowText).toContain("أحمد");
    expect(rowText).toContain("الإجمالي: 100.00 ← 120.00");
    expect(mockedGet).toHaveBeenCalledWith("/purchasing/orders/7/history/");
  });

  it("يظهر رسالة «لا توجد أحداث» عند مستند بلا حركة", async () => {
    mockedGet.mockResolvedValue([] as never);

    render(<DocumentHistoryPanel endpoint="/retail/returns/3/history/" />);

    expect(
      await screen.findByText("لا توجد أحداث مسجلة بعد."),
    ).toBeInTheDocument();
  });

  it("فشل تحميل السجل لا يمنع عرض المستند", async () => {
    mockedGet.mockRejectedValue(new Error("boom"));

    render(<DocumentHistoryPanel endpoint="/hr/bonus-runs/5/history/" />);

    expect(
      await screen.findByText("تعذّر تحميل السجل — أعد المحاولة لاحقًا."),
    ).toBeInTheDocument();
  });
});
