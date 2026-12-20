// بند ٢٥٧: تغيير فرع فاتورة الشراء كان يترك مخزن الاستلام القديم في الحالة،
// فيُرسل مع الفاتورة وهو ليس من مخازن الفرع الجديد (المنتقي يظهر فارغًا).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiDelete: vi.fn(),
    apiPatch: vi.fn(),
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
import PurchaseInvoicesPage from "../PurchaseInvoices";

const branches = [
  { id: 1, name: "الفرع الأول" },
  { id: 2, name: "الفرع الثاني" },
];

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/core/branches/")) return Promise.resolve(branches as never);
    if (path.startsWith("/warehouses/warehouses/")) {
      if (path.includes("branch=2")) {
        return Promise.resolve([{ id: 20, name: "مخزن الفرع الثاني", is_active: true }] as never);
      }
      return Promise.resolve([{ id: 10, name: "مخزن الفرع الأول", is_active: true }] as never);
    }
    if (path.startsWith("/currency/list/")) {
      return Promise.resolve({
        base_currency: { id: 1, code: "EGP", name_ar: "جنيه مصري" },
        currencies: [],
      } as never);
    }
    if (path.startsWith("/partners/suppliers/")) {
      return Promise.resolve([{ id: 5, name: "مورد الاختبار" }] as never);
    }
    return Promise.resolve([] as never);
  });
});

describe("فاتورة شراء — مخزن الاستلام", () => {
  it("يفرّغ المخزن المختار عند تغيير الفرع", async () => {
    render(
      <MemoryRouter initialEntries={["/purchasing/invoices/new"]}>
        <PurchaseInvoicesPage />
      </MemoryRouter>,
    );
    const branchSelect = (await screen.findByText("الفرع الأول")).closest("select")!;
    fireEvent.change(branchSelect, { target: { value: "1" } });

    const warehouseSelect = (await screen.findByText("مخزن الفرع الأول")).closest("select")!;
    fireEvent.change(warehouseSelect, { target: { value: "10" } });
    expect((warehouseSelect as HTMLSelectElement).value).toBe("10");

    fireEvent.change(branchSelect, { target: { value: "2" } });
    await waitFor(() => expect((warehouseSelect as HTMLSelectElement).value).toBe(""));
    // قائمة المخازن صارت مخازن الفرع الثاني، والمستودع القديم لم يُرسل.
    expect(await screen.findByText("مخزن الفرع الثاني")).toBeTruthy();
    expect(screen.queryByText("مخزن الفرع الأول")).toBeNull();
  });
});
