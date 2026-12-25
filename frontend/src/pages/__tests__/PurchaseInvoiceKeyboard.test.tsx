// فاتورة الشراء: خانة الباركود واختصارات الكيبورد (F2/F1).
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
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../../api";
import PurchaseInvoicesPage from "../PurchaseInvoices";

const cement = {
  id: 11,
  name: "أسمنت بورتلاندي",
  sku: "CEM-500",
  barcode: "622100214",
  unit: "شيكارة",
  purchase_price: "120",
  cost_price: "120",
  sale_price: "150",
  tax_rate: "14",
  tracking_mode: null,
};

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/retail/products/") && path.includes("barcode=622100214")) {
      return Promise.resolve([cement] as never);
    }
    if (path.endsWith("/retail/products/?company=1")) return Promise.resolve([cement] as never);
    if (path.startsWith("/partners/suppliers")) return Promise.resolve([{ id: 5, name: "مورد" }] as never);
    if (path.startsWith("/core/branches")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
    if (path.startsWith("/currency/list")) {
      return Promise.resolve({ base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] } as never);
    }
    return Promise.resolve([] as never);
  });
});

function setup() {
  return render(
    <MemoryRouter initialEntries={["/purchasing/invoices/new"]}>
      <PurchaseInvoicesPage />
    </MemoryRouter>,
  );
}

describe("PurchaseInvoicesPage — إدخال سريع", () => {
  it("خانة باركود في بنود فاتورة الشراء", async () => {
    setup();
    expect(await screen.findByLabelText("باركود أو كود الصنف")).toBeTruthy();
  });

  it("مسح باركود يملأ السطر بالصنف وسعر الشراء", async () => {
    const { container } = setup();
    const input = await screen.findByLabelText("باركود أو كود الصنف");
    fireEvent.change(input, { target: { value: "622100214" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => {
      const select = container.querySelector<HTMLSelectElement>("[data-kbd='product']");
      expect(select?.value).toBe("11");
    });
    const price = container.querySelector<HTMLInputElement>("[data-kbd='price']");
    expect(Number(price?.value)).toBe(120);
  });

  it("F1 يفتح الاختصارات", async () => {
    setup();
    await screen.findByLabelText("باركود أو كود الصنف");
    fireEvent.keyDown(window, { key: "F1" });
    expect(await screen.findByRole("dialog", { name: "اختصارات لوحة المفاتيح" })).toBeTruthy();
  });
});
