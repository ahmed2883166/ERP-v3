// تفاصيل الفاتورة: سطر البند يقرأ unit_price/line_total من الـAPI (لا حقل price غير الموجود).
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

import { apiGet } from "../../api";
import InvoicesPage from "../Invoices";

const invoice = {
  id: 21,
  number: "INV-21",
  invoice_date: "2026-12-01",
  status: "APPROVED",
  payment_method: "CASH",
  total: 1938,
  customer_name: "عميل نقدي",
  customer: 1,
  lines: [
    { id: 1, product: 5, product_name: "صنف أ", quantity: 10, unit_price: 120, tax_rate: 0, line_total: 1200 },
    { id: 2, product: 6, product_name: "صنف ب", quantity: 2, unit_price: 369, tax_rate: 0, line_total: 738 },
  ],
};

describe("InvoicesPage — تفاصيل الفاتورة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.startsWith("/retail/invoices/")) return Promise.resolve([invoice]);
      if (path.includes("/currency/list/")) {
        return Promise.resolve({ base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] });
      }
      return Promise.resolve([]);
    });
  });

  it("يعرض سعر وإجمالي كل سطر من unit_price/line_total", async () => {
    render(<MemoryRouter><InvoicesPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "التفاصيل" }));
    expect(await screen.findByText("صنف أ")).toBeTruthy();
    expect(screen.getByText("120.00")).toBeTruthy();
    expect(screen.getByText("1,200.00")).toBeTruthy();
    expect(screen.getByText("369.00")).toBeTruthy();
    expect(screen.getByText("738.00")).toBeTruthy();
    expect(screen.queryByText("0.00")).toBeNull();
  }, 30000);
});
