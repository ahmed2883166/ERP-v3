import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import ProductsPage from "../Products";
import TrialBalancePage from "../TrialBalance";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPut: vi.fn(), apiDelete: vi.fn() };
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

import { apiGet, apiPost } from "../../api";

const product = {
  id: 1,
  name: "منتج اختبار",
  barcode: "123",
  sale_price: 100,
  purchase_price: 70,
  tax_rate: 0,
  category: null,
  tracking_mode: "NONE",
};

describe("fixes19a — المنتجات وميزان المراجعة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiPost).mockReset();
  });

  it("عمود سعر الشراء يعرض purchase_price والحفظ يرسله", async () => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/retail/products/")) return Promise.resolve([product]);
      if (path.includes("/retail/categories/")) return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
    vi.mocked(apiPost).mockResolvedValue(product);
    render(<ProductsPage />);
    await waitFor(() => expect(screen.getByText("منتج اختبار")).toBeInTheDocument());
    expect(screen.getByRole("columnheader", { name: "سعر الشراء" })).toBeInTheDocument();
    expect(screen.getByText("70.00")).toBeInTheDocument();
    expect(screen.queryByText("سعر التكلفة")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/اسم المنتج/), { target: { value: "جديد" } });
    fireEvent.change(screen.getByLabelText(/سعر البيع/), { target: { value: "50" } });
    fireEvent.change(screen.getByLabelText(/سعر الشراء/), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ المنتج" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const payload = vi.mocked(apiPost).mock.calls[0][1] as Record<string, unknown>;
    expect(payload.purchase_price).toBe(30);
    expect(payload).not.toHaveProperty("cost_price");
  });

  it("ميزان المراجعة: الشهر الحالي افتراضيًا وتشغيل تلقائي مرة واحدة", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      rows: [],
      totals: { debit: 0, credit: 0 },
    });
    const { rerender } = render(<TrialBalancePage />);
    await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(1));
    const now = new Date();
    const pad = (n: number) => String(n).padStart(2, "0");
    const from = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-01`;
    const to = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
    const url = vi.mocked(apiGet).mock.calls[0][0] as string;
    expect(url).toContain(`date_from=${from}`);
    expect(url).toContain(`date_to=${to}`);
    const inputs = document.querySelectorAll('input[type="date"]');
    expect((inputs[0] as HTMLInputElement).value).toBe(from);
    expect((inputs[1] as HTMLInputElement).value).toBe(to);
    rerender(<TrialBalancePage />);
    expect(apiGet).toHaveBeenCalledTimes(1);
  });
});
