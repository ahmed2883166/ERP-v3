// S3-02: ترحيل التكاليف الإضافية يرفع تكلفة المخزون — يحتاج تأكيدًا
// يذكر المبلغ والأصناف المتأثرة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPostNoBody: vi.fn() };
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

import { apiGet, apiPostNoBody } from "../../api";
import LandedCostsPage from "../procurement/LandedCosts";

const doc = {
  id: 12,
  branch: 1,
  purchase_invoice: 3,
  invoice_number: "PI-3",
  supplier: 4,
  supplier_name: "مورد الشحن",
  number: "LC-00012",
  document_date: "2026-12-01",
  allocation_basis: "VALUE",
  status: "DRAFT",
  total_amount: "3500.00",
  cost_lines: [{ id: 1, kind: "FREIGHT", description: "شحن", amount: "3500.00" }],
  allocations: [
    { id: 1, invoice_line: 1, product: 7, product_name: "صنف أ", allocated_amount: "2000.00", cost_method: "FIFO", basis_weight: "1", remaining_quantity: "5", consumed_quantity: "0", unit_extra: "400", old_unit_cost: "50", new_unit_cost: "450" },
    { id: 2, invoice_line: 2, product: 8, product_name: "صنف ب", allocated_amount: "1500.00", cost_method: "FIFO", basis_weight: "1", remaining_quantity: "5", consumed_quantity: "0", unit_extra: "300", old_unit_cost: "40", new_unit_cost: "340" },
  ],
};

describe("LandedCostsPage — تأكيد ترحيل التكاليف الإضافية", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/procurement/landed-costs/")) return Promise.resolve([doc]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({ ...doc, status: "POSTED" });
    vi.spyOn(window, "confirm").mockReset();
  });

  it("لا ترحّل عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/procurement/landed-costs"]}>
        <LandedCostsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);

  it("ترحّل بعد التأكيد ورسالة التأكيد تذكر المبلغ والأصناف", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    render(
      <MemoryRouter initialEntries={["/procurement/landed-costs"]}>
        <LandedCostsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/procurement/landed-costs/12/post/"),
    );
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("LC-00012");
    expect(message).toContain("3,500.00");
    expect(message).toContain("صنف أ");
    expect(message).toContain("صنف ب");
  }, 30000);
});
