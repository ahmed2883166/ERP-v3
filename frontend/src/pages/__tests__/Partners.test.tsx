import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import PartnersPage from "../Partners";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPut: vi.fn(),
    apiDelete: vi.fn(),
  };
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
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet, apiPost, apiPut } from "../../api";

const customer = {
  id: 1,
  name: "عميل اختبار",
  phone: "01000000001",
  email: "",
  opening_balance: 5000,
  credit_limit: 0,
  discount_percent: 0,
  discount_fixed: 0,
  payment_term: null,
  outstanding: 5000,
  credit_status: "ok",
};

describe("PartnersPage — الرصيد الافتتاحي", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/partners/customers/")) return Promise.resolve([customer]);
      if (path.includes("/partners/suppliers/")) return Promise.resolve([]);
      if (path.includes("/partners/payment-terms/")) return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.mocked(apiPost).mockResolvedValue({ ...customer, opening_balance: 7000 });
    vi.mocked(apiPut).mockResolvedValue(customer);
  });

  async function renderAndEdit() {
    render(
      <MemoryRouter>
        <PartnersPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("عميل اختبار")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "تعديل" }));
  }

  it("حقل الرصيد الافتتاحي معطّل في وضع التعديل، وحفظ التعديل لا يرسله", async () => {
    await renderAndEdit();
    // حقل الرصيد الافتتاحي الرقمي فقط: التاريخ المجاور (تاريخ الرصيد
    // الافتتاحي) يحمل نفس النص في اسمه المعروف، فلا يُخلط بالرصيد.
    const inputs = screen
      .getAllByLabelText(/الرصيد الافتتاحي/)
      .filter((el) => el.getAttribute("type") === "number");
    // الأول نموذج العملاء (وضع التعديل) — معطّل؛ الثاني نموذج الموردين — مفعّل.
    expect(inputs[0]).toBeDisabled();
    expect(inputs[1]).not.toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));
    await waitFor(() => expect(apiPut).toHaveBeenCalled());
    const payload = vi.mocked(apiPut).mock.calls[0][1] as Record<string, unknown>;
    expect(payload).not.toHaveProperty("opening_balance");
    // تاريخ الرصيد الافتتاحي لا يُرسل في التعديل أيضًا: تعديله من هنا
    // يتجاوز إجراء «تعديل الرصيد الافتتاحي» الذي يسجل السبب في التدقيق.
    expect(payload).not.toHaveProperty("opening_date");
  });

  it("تعديل الرصيد الافتتاحي ينادي إجراء adjust-opening-balance بالجسم الصحيح", async () => {
    await renderAndEdit();
    fireEvent.change(screen.getByLabelText(/الرصيد الافتتاحي الجديد/), { target: { value: "7000" } });
    fireEvent.change(screen.getByLabelText(/سبب التعديل/), { target: { value: "تصحيح رصيد" } });
    fireEvent.click(screen.getByRole("button", { name: "تعديل الرصيد الافتتاحي" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    expect(apiPost).toHaveBeenCalledWith("/partners/customers/1/adjust-opening-balance/?company=1", {
      new_opening_balance: 7000,
      reason: "تصحيح رصيد",
    });
  });
});
