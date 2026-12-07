import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import SupplierPaymentsPage from "../SupplierPayments";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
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
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet, apiPostNoBody } from "../../api";

const posted = {
  id: 7,
  number: "PAY-7",
  payment_date: "2026-12-01",
  amount: 500,
  supplier_name: "مورد اختبار",
  treasury_name: "الخزينة",
  status: "POSTED",
  reversal_entry: null,
  allocations: [],
};
const reversed = { ...posted, id: 8, number: "PAY-8", status: "REVERSED", reversal_entry: 99 };

describe("SupplierPaymentsPage — عكس الدفعة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/purchasing/payments/")) return Promise.resolve([posted, reversed]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockResolvedValue({ ...posted, status: "REVERSED" });
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("يعرض الحالة وزر العكس للمرحّلة فقط ويستدعي نقطة العكس بعد التأكيد", async () => {
    render(<SupplierPaymentsPage />);
    expect(await screen.findByText("PAY-7")).toBeTruthy();
    expect(screen.getByText("مرحّلة")).toBeTruthy();
    expect(screen.getByText("معكوسة")).toBeTruthy();

    const buttons = screen.getAllByRole("button", { name: "عكس" });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);

    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/purchasing/payments/7/reverse/"),
    );
    expect(window.confirm).toHaveBeenCalled();
  }, 30000);

  it("لا يعكس عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(<SupplierPaymentsPage />);
    const button = await screen.findByRole("button", { name: "عكس" });
    fireEvent.click(button);
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);
});
