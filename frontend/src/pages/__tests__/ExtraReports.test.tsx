// ثلاثة تقارير كانت الـAPI بتاعها جاهز ومفيش لها شاشة (٢٧/١٢):
// فجوات الحسابات الرقابية · مقترحات إعادة الطلب · مطابقة قيمة المخزون
// بالدفتر. الاختبار يتأكد إن كل شاشة بتفتح، بتطلب الـendpoint الصح،
// وبتعرض صفوفها — مش بس إن الملف موجود.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiDownload: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet } from "../../api";
import {
  ControlAccountGapsPage,
  InventoryBookValueReconciliationPage,
  ReorderSuggestionsPage,
} from "../reports/ExtraReports";

const urls = () => vi.mocked(apiGet).mock.calls.map((call) => String(call[0]));
const wrap = (node: React.ReactNode) => render(<MemoryRouter>{node}</MemoryRouter>);

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
});

describe("التقارير اللي كانت بلا شاشة", () => {
  it("فجوات الحسابات الرقابية: بتطلب endpoint وبتعرض الفرق", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      as_of: "2026-12-27",
      gap_count: 1,
      gap_total: "150.00",
      unmapped_count: 0,
      rows: [
        {
          code: "1100",
          account: "العملاء",
          control_for: "ذمم العملاء",
          subledger_total: "1000.00",
          ledger_balance: "1150.00",
          difference: "150.00",
          status: "فرق يحتاج تسوية",
        },
      ],
    } as never);
    wrap(<ControlAccountGapsPage />);
    expect(await screen.findByText("العملاء")).toBeTruthy();
    expect(urls().some((url) => url.includes("/reports/control-account-gaps/"))).toBe(true);
    expect(screen.getByText("فرق")).toBeTruthy();
  });

  // البادج لازم يقرأ status من الـAPI: «بلا دفتر فرعي» بترجع difference = null،
  // والحكم على difference كان بيحوّل null لصفر ويعرضها «مطابق» وهي مش كده.
  it("حساب بلا دفتر فرعي: بيظهر بحالته من الـAPI مش «مطابق» ومفيش أصفار وهمية", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      as_of: "2026-12-27",
      gap_count: 0,
      gap_total: "0.00",
      unmapped_count: 1,
      rows: [
        {
          code: "1150",
          account: "ذمم أخرى",
          control_for: "",
          subledger_total: null,
          ledger_balance: "500.00",
          difference: null,
          status: "بلا دفتر فرعي",
        },
      ],
    } as never);
    wrap(<ControlAccountGapsPage />);
    expect(await screen.findByText("بلا دفتر فرعي")).toBeTruthy();
    expect(screen.queryByText("مطابق")).toBeNull();
    // الدفتري الفرعي والفرق بيظهروا «—» مش 0.00
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });

  it("مقترحات إعادة الطلب: بتعرض الصنف والكمية المقترحة", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      as_of: null,
      count: 1,
      total_suggested_quantity: "12",
      total_net_quantity: "12",
      total_estimated_value: "600.00",
      rows: [
        {
          product_id: 4,
          product_name: "صنف تحت الحد",
          sku: "SKU-4",
          branch_id: 1,
          branch_name: "الفرع الرئيسي",
          branch_quantity: "3",
          reorder_level: "15",
          suggested_quantity: "12",
          incoming_quantity: null,
          net_suggested_quantity: "12",
          estimated_value: "600.00",
        },
      ],
    } as never);
    wrap(<ReorderSuggestionsPage />);
    expect(await screen.findByText("صنف تحت الحد")).toBeTruthy();
    expect(urls().some((url) => url.includes("/reports/reorder-suggestions/"))).toBe(true);
    expect(screen.getByText("الكمية المقترحة")).toBeTruthy();
  });

  it("مطابقة قيمة المخزون: بتعرض الفرق لكل فرع", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      branches: [
        {
          branch_id: 1,
          branch_name: "الفرع الرئيسي",
          inventory_book_value: "5000.00",
          gl_1200_balance: "4800.00",
          difference: "200.00",
          needs_review: true,
        },
      ],
      rows_needing_review: 1,
    } as never);
    wrap(<InventoryBookValueReconciliationPage />);
    expect(await screen.findByText("الفرع الرئيسي")).toBeTruthy();
    expect(
      urls().some((url) => url.includes("/reports/inventory-book-value-reconciliation/")),
    ).toBe(true);
    expect(screen.getByText("مراجعة")).toBeTruthy();
  });
});
