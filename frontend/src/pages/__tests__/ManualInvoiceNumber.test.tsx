// شاشات فاتورة البيع وفاتورة الشراء: خانة رقم الفاتورة ظاهرة في الترويسة،
// ويكتبها من يملك صلاحية الترحيل (قرار ١٨/١٢/٢٠٢٦).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const canPost = { value: true };

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn((path: string) =>
      Promise.resolve(
        path.includes("/currency/list/")
          ? { base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] }
          : [],
      ),
    ),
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
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: (perm: string) => (perm.endsWith(":post") ? canPost.value : true),
  }),
}));

import InvoicesPage from "../Invoices";
import PurchaseInvoicesPage from "../PurchaseInvoices";

const PLACEHOLDER = "اتركه فارغًا ليأخذ الرقم التالي عند الترحيل";

describe("خانة رقم الفاتورة في ترويسة الشاشة", () => {
  beforeEach(() => {
    canPost.value = true;
  });

  it("فاتورة البيع: الخانة ظاهرة وقابلة للكتابة لمن يملك صلاحية الترحيل", async () => {
    render(
      <MemoryRouter initialEntries={["/retail/invoices/new"]}>
        <InvoicesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText("رقم الفاتورة")).toBeTruthy();
    const field = screen.getByPlaceholderText(PLACEHOLDER);
    expect((field as HTMLInputElement).disabled).toBe(false);
  });

  it("فاتورة البيع: الخانة معطّلة لمن لا يملك صلاحية الترحيل", async () => {
    canPost.value = false;
    render(
      <MemoryRouter initialEntries={["/retail/invoices/new"]}>
        <InvoicesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText("رقم الفاتورة")).toBeTruthy();
    const field = screen.getByPlaceholderText(PLACEHOLDER);
    expect((field as HTMLInputElement).disabled).toBe(true);
  });

  it("فاتورة الشراء: الخانة ظاهرة في الترويسة", async () => {
    render(
      <MemoryRouter initialEntries={["/purchasing/invoices/new"]}>
        <PurchaseInvoicesPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText("رقم الفاتورة")).toBeTruthy();
    const field = screen.getByPlaceholderText(PLACEHOLDER);
    expect((field as HTMLInputElement).disabled).toBe(false);
  });
});
