// شاشة فاتورة البيع: إدخال بالباركود واختصارات الكيبورد (F1/F2/Enter).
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
import InvoicesPage from "../Invoices";

const cement = {
  id: 11,
  name: "أسمنت بورتلاندي",
  sku: "CEM-500",
  barcode: "622100214",
  sale_price: 150,
  purchase_price: 120,
  tax_rate: 14,
  base_unit: null,
};

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/retail/products/") && path.includes("barcode=622100214")) {
      return Promise.resolve([cement] as never);
    }
    // قائمة الأصناف في الشاشة: بلا الصنف في القائمة لا يقبل <select> قيمته.
    if (path.endsWith("/retail/products/?company=1")) {
      return Promise.resolve([cement] as never);
    }
    if (path.includes("/currency/list/")) {
      return Promise.resolve({
        base_currency: { id: 1, code: "EGP", name_ar: "جنيه" },
        currencies: [],
      } as never);
    }
    return Promise.resolve([] as never);
  });
});

function setup() {
  return render(
    <MemoryRouter initialEntries={["/retail/invoices/new"]}>
      <InvoicesPage />
    </MemoryRouter>,
  );
}

describe("InvoicesPage — إدخال سريع", () => {
  it("كل سطر فيه خانة باركود", async () => {
    setup();
    expect(await screen.findByLabelText("باركود أو كود الصنف")).toBeTruthy();
  });

  it("مسح باركود يضيف السطر بالكمية ١ والسعر الافتراضي", async () => {
    const { container } = setup();
    const input = await screen.findByLabelText("باركود أو كود الصنف");
    fireEvent.change(input, { target: { value: "622100214" } });
    fireEvent.keyDown(input, { key: "Enter" });
    // خانة الصنف بقت منتقي بحث: القيمة المختارة تُقرأ من data-value.
    await waitFor(() => {
      const product = container.querySelector<HTMLInputElement>("[data-kbd='product']");
      expect(product?.getAttribute("data-value")).toBe("11");
    });
    const qty = container.querySelector<HTMLInputElement>("[data-kbd='qty']");
    expect(Number(qty?.value)).toBe(1);
    const price = container.querySelector<HTMLInputElement>("[data-kbd='price']");
    expect(Number(price?.value)).toBe(150);
  });

  it("F1 يفتح قائمة الاختصارات وF2 ينقل التركيز لخانة الباركود", async () => {
    setup();
    await screen.findByLabelText("باركود أو كود الصنف");
    fireEvent.keyDown(window, { key: "F1" });
    expect(await screen.findByRole("dialog", { name: "اختصارات لوحة المفاتيح" })).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.keyDown(window, { key: "F2" });
    expect(document.activeElement).toBe(screen.getByLabelText("باركود أو كود الصنف"));
  });
});
