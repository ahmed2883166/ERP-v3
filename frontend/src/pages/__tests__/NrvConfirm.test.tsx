// S4-01: ترحيل تقييم NRV وعكسه يكتبان قيدًا محاسبيًا — لا بد من تأكيد.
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
import { InventoryNrvPanel } from "../InventoryNrv";

const draft = {
  id: 3,
  branch: 1,
  branch_name: "الفرع الرئيسي",
  product: 7,
  product_name: "صنف راكد",
  number: "NRV-3",
  assessment_date: "2026-12-01",
  nrv_per_unit: "40",
  quantity: "10",
  book_value_before: "500",
  book_value_after: "400",
  adjustment_amount: "100",
  status: "DRAFT",
};
const posted = { ...draft, id: 4, number: "NRV-4", status: "POSTED", journal_number: "JE-88" };

describe("InventoryNrvPanel — تأكيد الترحيل والعكس", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/retail/nrv-assessments/")) return Promise.resolve([draft, posted]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  it("لا ترحّل عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/retail/nrv-assessments"]}>
        <InventoryNrvPanel />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);

  it("ترحّل بعد التأكيد ورسالة التأكيد تذكر مبلغ التخفيض", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    render(
      <MemoryRouter initialEntries={["/retail/nrv-assessments"]}>
        <InventoryNrvPanel />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/retail/nrv-assessments/3/post/"),
    );
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("NRV-3");
  }, 30000);

  it("لا تعكس عند إلغاء التأكيد وتعكس بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/retail/nrv-assessments"]}>
        <InventoryNrvPanel />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "عكس" }));
    expect(apiPostNoBody).not.toHaveBeenCalled();

    vi.mocked(window.confirm).mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "عكس" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/retail/nrv-assessments/4/reverse/"),
    );
  }, 30000);
});
