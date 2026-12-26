// M-088: تحذير الخادم «حجز أمر البيع لم يُحرَّر» يظهر للمستخدم بعد العكس.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiPatch: vi.fn(),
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
import InvoicesPage from "../Invoices";

const invoice = {
  id: 21,
  number: "INV-21",
  invoice_date: "2026-12-20",
  status: "POSTED",
  payment_method: "CREDIT",
  total: 500,
  customer_name: "عميل تحويل",
  customer: 2,
  returned_amount: 0,
  lines: [],
};

const WARNING =
  "تم تنفيذ إجراء الفاتورة، لكن لم يُحرَّر حجز أمر البيع: الفاتورة تحمل سطورًا غير ناتجة من تحويل.";

describe("InvoicesPage — تحذير حجز أمر البيع", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.startsWith("/retail/invoices/")) return Promise.resolve([invoice]);
      if (path.includes("/currency/list/")) {
        return Promise.resolve({ base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] });
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ order_reservation_warning: WARNING });
    vi.spyOn(window, "prompt").mockReturnValue("عكس لأجل الاختبار");
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("shows the server warning after reversing an invoice", async () => {
    render(
      <MemoryRouter>
        <InvoicesPage />
      </MemoryRouter>,
    );
    // زر العكس داخل قائمة إجراءات الصف.
    fireEvent.click((await screen.findAllByTitle("إجراءات أخرى"))[0]);
    fireEvent.click(await screen.findByRole("button", { name: "عكس" }));
    expect(await screen.findByText(WARNING)).toBeTruthy();
  });
});
