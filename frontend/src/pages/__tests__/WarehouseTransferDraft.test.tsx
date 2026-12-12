// S3-01: فشل ترحيل تحويل المخازن لا يعني أن التحويل لم يُحفظ — الرسالة
// تقول إنه حُفظ كمسودة برقمه، والنموذج يُفرَّغ فلا يتكرر التحويل.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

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

import { apiGet, apiPost, apiPostNoBody } from "../../api";
import WarehouseTransfersPage from "../warehouses/Transfers";
import { MemoryRouter } from "react-router-dom";

const warehouses = [
  { id: 1, code: "A", name: "مخزن أ", branch: 1, branch_name: "الفرع الرئيسي", is_default: true },
  { id: 2, code: "B", name: "مخزن ب", branch: 1, branch_name: "الفرع الرئيسي", is_default: false },
];
const product = { id: 7, name: "صنف التحويل", sku: "TRF-1" };

describe("WarehouseTransfersPage — إنشاء ثم ترحيل", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/warehouses/warehouses/lookup/")) return Promise.resolve(warehouses);
      if (path.includes("/warehouses/warehouses/availability/")) {
        return Promise.resolve([{ warehouse_id: 1, quantity: "3" }]);
      }
      if (path.includes("/warehouses/warehouses/")) return Promise.resolve(warehouses);
      if (path.includes("/warehouses/transfers/")) return Promise.resolve([]);
      if (path.includes("/retail/products/")) return Promise.resolve([product]);
      if (path.includes("/core/branches/")) {
        return Promise.resolve([{ id: 1, name: "الفرع الرئيسي", code: "MAIN" }]);
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ id: 44, number: "WT-00044", status: "DRAFT" });
  });

  const fillForm = async () => {
    render(
      <MemoryRouter initialEntries={["/warehouses/transfers/new"]}>
        <WarehouseTransfersPage />
      </MemoryRouter>,
    );
    const selects = await screen.findAllByRole("combobox");
    // فرع المصدر، مخزن المصدر، مخزن الوجهة
    fireEvent.change(selects[0], { target: { value: "1" } });
    await waitFor(() => expect(screen.getByText("A — مخزن أ")).toBeInTheDocument());
    fireEvent.change(screen.getAllByRole("combobox")[1], { target: { value: "1" } });
    fireEvent.change(screen.getAllByRole("combobox")[2], { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("المنتج"), { target: { value: "7" } });
    fireEvent.change(screen.getByLabelText("الكمية"), { target: { value: "2" } });
  };

  const submit = () =>
    fireEvent.click(screen.getByRole("button", { name: "إنشاء وترحيل التحويل" }));

  it("تقول إن التحويل حُفظ كمسودة برقمه عندما يفشل الترحيل", async () => {
    vi.mocked(apiPostNoBody).mockRejectedValue(new Error("رصيد غير كافٍ للمنتج (المتاح 3)"));
    await fillForm();
    submit();
    await waitFor(() =>
      expect(screen.getByText(/WT-00044/)).toBeInTheDocument(),
    );
    const message = screen.getByText(/WT-00044/).textContent ?? "";
    expect(message).toContain("كمسودة");
    expect(message).toContain("رصيد غير كافٍ");
    // النموذج أُفرغ: لا منتج مختار، فلا إعادة إدخال لنفس التحويل.
    expect((screen.getByLabelText("المنتج") as HTMLSelectElement).value).toBe("");
  }, 30000);

  it("تعرض المتاح في مخزن المصدر قبل الترحيل", async () => {
    await fillForm();
    await waitFor(() => expect(screen.getByText(/المتاح في A/)).toBeInTheDocument());
    expect(screen.getByText(/المتاح في A/).textContent).toContain("3");
    submit();
    await waitFor(() => expect(apiPostNoBody).toHaveBeenCalledWith("/warehouses/transfers/44/post/"));
  }, 30000);
});
