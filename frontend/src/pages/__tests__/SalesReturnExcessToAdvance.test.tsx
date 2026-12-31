// زائد مرتجع البيع عن رصيد العميل: الخيار يظهر على شاشة الترحيل حين يوجد
// زائد فعلًا (رقمه من الخادم)، ومُحدَّد افتراضيًا (عُرف الشركات: التزام مقدمة
// 2140 لا رصيد سالب على 1100)، ويُرسل مع طلب الترحيل كما اختاره المحاسب.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiDelete: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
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

import { apiGet, apiPost } from "../../api";
import SalesReturnDetailPage from "../SalesReturnDetail";

const baseReturn = {
  id: 5,
  number: undefined,
  return_date: "2026-12-31",
  status: "DRAFT",
  customer: 2,
  customer_name: "عميل زائد",
  sales_invoice: 11,
  branch_name: "الفرع الرئيسي",
  subtotal: 100,
  discount_total: 0,
  tax_total: 0,
  total: 100,
  lines: [
    {
      id: 1,
      product: 3,
      product_name: "صنف أ",
      quantity: "1",
      unit_price: "100",
      tax_rate: "0",
      line_total: "100",
    },
  ],
};

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/retail/returns/5"]}>
      <Routes>
        <Route path="/retail/returns/:id" element={<SalesReturnDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("SalesReturnDetailPage — الزائد عن رصيد العميل", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("يعرض الخيار مُحددًا حين يُبلّغ الخادم بزائد، ويرسله مع الترحيل", async () => {
    vi.mocked(apiGet).mockResolvedValue({ ...baseReturn, excess_to_advance_amount: "100.00" });
    renderPage();
    const checkbox = await screen.findByRole("checkbox");
    expect(checkbox).toBeChecked();
    expect(screen.getByText(/الزائد عن رصيد العميل/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "ترحيل" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/retail/returns/5/post/", {
        excess_to_customer_advance: true,
      }),
    );
  });

  it("إلغاء التحديد يرسل الخيار مغلقًا (السلوك القائم: رصيد دائن على 1100)", async () => {
    vi.mocked(apiGet).mockResolvedValue({ ...baseReturn, excess_to_advance_amount: "100.00" });
    renderPage();
    const checkbox = await screen.findByRole("checkbox");
    fireEvent.click(checkbox);
    expect(checkbox).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "ترحيل" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/retail/returns/5/post/", {
        excess_to_customer_advance: false,
      }),
    );
  });

  it("لا خيار ولا إرسال للحقل حين لا زائد (المرتجع داخل المستحق)", async () => {
    vi.mocked(apiGet).mockResolvedValue({ ...baseReturn, excess_to_advance_amount: null });
    renderPage();
    await screen.findByText("البنود");
    expect(screen.queryByRole("checkbox")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "ترحيل" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/retail/returns/5/post/", {}));
  });
});
