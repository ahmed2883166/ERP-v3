// S2-06: تجاوز حد ائتمان العميل لا يُرحَّل إلا بعد تأكيد صريح.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
let allowed: string[] | null = null;
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: (code: string) => allowed?.includes(code) ?? true }),
}));

import { apiGet, apiPost, apiPostNoBody } from "../../api";
import InvoicesPage from "../Invoices";

const invoice = {
  id: 11,
  number: "INV-11",
  invoice_date: "2026-12-01",
  status: "APPROVED",
  payment_method: "CREDIT",
  total: 90000,
  customer_name: "عميل تجاوز الحد",
  customer: 2,
  lines: [],
};

describe("InvoicesPage — تأكيد تجاوز حد الائتمان", () => {
  beforeEach(() => {
    allowed = null;
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.startsWith("/retail/invoices/")) return Promise.resolve([invoice]);
      if (path.includes("/currency/list/")) {
        return Promise.resolve({ base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] });
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockRejectedValue(new Error("تجاوز حد الائتمان للعميل"));
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  // الإجراءات الأساسية في الصف: عرض (التفاصيل) · تعديل · حذف، والباقي — ومنه
  // «ترحيل» — داخل قائمة «…».
  const openRowMenu = () => {
    fireEvent.click(screen.getAllByTitle("إجراءات أخرى")[0]);
  };

  const reachOverride = async () => {
    render(<MemoryRouter><InvoicesPage /></MemoryRouter>);
    await screen.findAllByRole("button", { name: "التفاصيل" });
    openRowMenu();
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    await screen.findByText("تجاوز حد الائتمان للعميل");
    openRowMenu();
    return screen.findByRole("button", { name: "تجاوز الحد والترحيل" });
  };

  it("lets a read-only user open invoice details and printing without offering posting", async () => {
    allowed = ["retail:view"];
    render(<MemoryRouter><InvoicesPage /></MemoryRouter>);
    // «التفاصيل» ظاهرة على الصف، و«ترحيل» و«طباعة» جوه المنيو.
    expect(await screen.findByTitle("إجراءات أخرى")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "التفاصيل" })[0]).toBeVisible();
    openRowMenu();
    expect(screen.queryByRole("button", { name: "ترحيل" })).not.toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "طباعة" })).toBeVisible();
  });

  it("does not offer a credit override to a posting role without approval permission", async () => {
    allowed = ["retail:view", "retail:post"];
    render(<MemoryRouter><InvoicesPage /></MemoryRouter>);
    await screen.findAllByRole("button", { name: "التفاصيل" });
    await screen.findAllByRole("button", { name: "التفاصيل" });
    openRowMenu();
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    await screen.findByText("تجاوز حد الائتمان للعميل");
    openRowMenu();
    expect(screen.queryByRole("button", { name: "تجاوز الحد والترحيل" })).not.toBeInTheDocument();
  });

  it("لا تتجاوز الحد عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    const button = await reachOverride();
    fireEvent.click(button);
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تتجاوز الحد وترحّل بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    const button = await reachOverride();
    fireEvent.click(button);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/retail/invoices/11/post/", { allow_over_limit: true }),
    );
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("INV-11");
    expect(message).toContain("90,000.00");
  }, 30000);
});
