// شاشة «المخزون» التشغيلية اتشالت (٢٧/١٢) وكل محتواها بقى في «تقرير
// المخزون»: نفس الأعمدة (الفرع · المخزن · كمية المخزن · إجمالي الفرع ·
// التكلفة · القيمة · حد إعادة الطلب · الحالة · الراكد) وفلتر «الراكد فقط».
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiDownload: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, branch: 1, is_superuser: true },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet } from "../../api";
import { StockReportPage } from "../Reports";

const ROWS = [
  {
    product_id: 1,
    product_name: "صنف متحرك",
    sku: "SKU-1",
    branch_id: 1,
    branch_name: "الفرع الرئيسي",
    warehouse_id: 2,
    warehouse_name: "المخزن أ",
    quantity: 10,
    branch_quantity: 12,
    unit_cost: 5,
    value: 50,
    reorder_level: 4,
    low_stock: false,
    last_movement_date: "2026-12-20",
    days_since_last_movement: 7,
    slow_moving: false,
  },
  {
    product_id: 2,
    product_name: "صنف راكد",
    sku: "SKU-2",
    branch_id: 1,
    branch_name: "الفرع الرئيسي",
    warehouse_id: 2,
    warehouse_name: "المخزن أ",
    quantity: 3,
    branch_quantity: 3,
    unit_cost: 7,
    value: 21,
    reorder_level: 5,
    low_stock: true,
    last_movement_date: "2026-06-01",
    days_since_last_movement: 209,
    slow_moving: true,
  },
];

const renderPage = () =>
  render(
    <MemoryRouter>
      <StockReportPage />
    </MemoryRouter>,
  );

describe("تقرير المخزون — بديل شاشة المخزون", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockImplementation((url: string) => {
      if (String(url).includes("/core/branches/")) {
        return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
      }
      return Promise.resolve({ rows: ROWS, total_value: 71, slow_moving_count: 1 } as never);
    });
  });

  it("بيعرض الفرع والمخزن وحد إعادة الطلب والحالة — أعمدة الشاشة القديمة", async () => {
    renderPage();
    await screen.findByText("صنف متحرك");
    expect(screen.getAllByText("الفرع الرئيسي").length).toBeGreaterThan(0);
    expect(screen.getAllByText("المخزن أ").length).toBeGreaterThan(0);
    expect(screen.getByText("حد إعادة الطلب")).toBeTruthy();
    expect(screen.getByText("منخفض")).toBeTruthy();
    expect(screen.getByText("راكد 209 يومًا")).toBeTruthy();
  });

  it("فلتر «الراكد فقط» يخفي غير الراكد", async () => {
    renderPage();
    await screen.findByText("صنف متحرك");
    fireEvent.click(screen.getByLabelText("الراكد فقط"));
    expect(screen.queryByText("صنف متحرك")).toBeNull();
    expect(screen.getByText("صنف راكد")).toBeTruthy();
  });
});
