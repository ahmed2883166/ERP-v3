// شاشة انحراف أسعار الشراء: تقرأ الـAPI الفعلي، تعرض البنود ومتوسط كل صنف،
// وتشرح في تنبيه إن المرجع هو آخر فاتورة شراء سابقة لا سعر السوق.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../../api";
import { PurchasePriceVariancePage } from "../reports/PurchasePriceVariance";

const report = {
  date_from: "2026-12-01",
  date_to: "2026-12-16",
  count: 3,
  rows: [
    {
      order_number: "PO-00001",
      order_date: "2026-12-02",
      supplier_name: "مورد الحديد",
      product_id: 7,
      product_name: "حديد تسليح",
      old_price: "50.00",
      new_price: "60.00",
      variance_percent: "20.00",
    },
    {
      order_number: "PO-00002",
      order_date: "2026-12-05",
      supplier_name: "مورد الحديد",
      product_id: 7,
      product_name: "حديد تسليح",
      old_price: "60.00",
      new_price: "54.00",
      variance_percent: "-10.00",
    },
    {
      order_number: "PO-00003",
      order_date: "2026-12-08",
      supplier_name: "مورد الأسمنت",
      product_id: 9,
      product_name: "أسمنت",
      old_price: "100.00",
      new_price: "100.00",
      variance_percent: "0.00",
    },
  ],
};

describe("PurchasePriceVariancePage — انحراف أسعار الشراء", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockResolvedValue(report);
  });

  const renderPage = () => render(<PurchasePriceVariancePage />);

  it("يقرأ تقرير انحراف الأسعار بالفترة المطبَّقة", async () => {
    renderPage();
    await waitFor(() =>
      expect(apiGet).toHaveBeenCalledWith(expect.stringContaining("/reports/purchase-price-variance/")),
    );
    expect(vi.mocked(apiGet).mock.calls[0][0]).toContain("date_from=");
    expect(vi.mocked(apiGet).mock.calls[0][0]).toContain("date_to=");
  });

  it("يعرض البنود بالسعر السابق والجديد والنسبة بإشارتها", async () => {
    renderPage();
    expect(await screen.findByText("PO-00001")).toBeInTheDocument();
    // الصنف يظهر في جدول البنود وفي جدول متوسطات الأصناف معًا.
    expect(screen.getAllByText("حديد تسليح").length).toBeGreaterThanOrEqual(1);
    // +20% يظهر في صف البند وفي بطاقة «أعلى ارتفاع» معًا.
    expect(screen.getAllByText("+20.00%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("-10.00%")).toBeInTheDocument();
    expect(screen.getAllByText("0.00%").length).toBeGreaterThanOrEqual(1);
  });

  it("يحسب متوسط الانحراف لكل صنف من البنود نفسها", async () => {
    renderPage();
    // حديد تسليح: (+20 و -10) ÷ 2 = +5.00%
    expect(await screen.findByText("متوسط الانحراف لكل صنف")).toBeInTheDocument();
    expect(screen.getByText("+5.00%")).toBeInTheDocument();
  });

  it("يشرح في التنبيه حدود المقارنة", async () => {
    renderPage();
    await screen.findByText("PO-00001");
    const notice = document.querySelector(".notice-box");
    expect(notice?.textContent).toContain("آخر فاتورة شراء مرحّلة");
    expect(notice?.textContent).toContain("ليست مقارنة بسعر السوق");
  });

  it("يعيد الطلب عند تغيير الفترة والضغط على عرض", async () => {
    renderPage();
    await screen.findByText("PO-00001");
    const from = screen.getAllByRole("textbox")[0];
    fireEvent.change(from, { target: { value: "2026-11-01" } });
    fireEvent.click(screen.getByRole("button", { name: "عرض" }));
    await waitFor(() =>
      expect(
        vi.mocked(apiGet).mock.calls.some((call) => String(call[0]).includes("date_from=2026-11-01")),
      ).toBe(true),
    );
  });

  it("يعرض حالة فارغة واضحة بلا بنود", async () => {
    vi.mocked(apiGet).mockResolvedValue({ ...report, count: 0, rows: [] });
    renderPage();
    expect(await screen.findByText("لا بنود قابلة للمقارنة في هذه الفترة.")).toBeInTheDocument();
  });
});
