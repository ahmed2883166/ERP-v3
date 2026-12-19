// dec18: شاشات عيوب المبيعات — تحويل أمر بكميات، وترحيل فاتورة من مخزن محدد.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

import { apiGet, apiPost } from "../../api";
import InvoicesPage from "../Invoices";
import SalesOrdersPage from "../SalesOrders";

const order = {
  id: 7,
  number: "SO-7",
  order_date: "2026-12-18",
  status: "CONFIRMED",
  customer: 2,
  customer_name: "عميل",
  total: 1000,
  lines: [
    {
      id: 71,
      product: 3,
      product_name: "صنف أ",
      quantity: 10,
      invoiced_quantity: 0,
      unit_price: 100,
      tax_rate: 0,
      line_total: 1000,
    },
  ],
};

const invoice = {
  id: 11,
  number: "INV-11",
  branch: 1,
  invoice_date: "2026-12-01",
  status: "APPROVED",
  payment_method: "CREDIT",
  total: 500,
  customer: 2,
  customer_name: "عميل",
  lines: [],
};

describe("شاشة أوامر البيع — تحويل بكميات", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.startsWith("/retail/orders/")) return Promise.resolve([order]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ id: 99, number: "INV-99" });
  });

  it("sends the edited quantity instead of the whole remaining amount", async () => {
    render(
      <MemoryRouter>
        <SalesOrdersPage />
      </MemoryRouter>,
    );
    fireEvent.click((await screen.findAllByTitle("إجراءات أخرى"))[0]);
    fireEvent.click(await screen.findByRole("button", { name: "تحويل لفاتورة" }));
    const quantity = await screen.findByDisplayValue("10");
    fireEvent.change(quantity, { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "تحويل" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/retail/orders/7/convert_to_invoice/", {
        lines: [{ line: 71, quantity: "4" }],
      }),
    );
  });

  it("refuses to convert with every quantity cleared", async () => {
    render(
      <MemoryRouter>
        <SalesOrdersPage />
      </MemoryRouter>,
    );
    fireEvent.click((await screen.findAllByTitle("إجراءات أخرى"))[0]);
    fireEvent.click(await screen.findByRole("button", { name: "تحويل لفاتورة" }));
    fireEvent.change(await screen.findByDisplayValue("10"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "تحويل" }));
    expect(await screen.findByText("حدد كمية لبند واحد على الأقل.")).toBeVisible();
    expect(apiPost).not.toHaveBeenCalled();
  });
});

describe("شاشة فواتير البيع — ترحيل من مخزن محدد", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.startsWith("/retail/invoices/")) return Promise.resolve([invoice]);
      if (path.startsWith("/warehouses/warehouses/")) {
        return Promise.resolve([
          { id: 4, code: "MAIN", name: "الرئيسي", branch: 1, is_default: true },
          { id: 5, code: "B", name: "مخزن ب", branch: 1 },
        ]);
      }
      if (path.includes("/currency/list/")) {
        return Promise.resolve({ base_currency: { id: 1, code: "EGP", name_ar: "جنيه" }, currencies: [] });
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
  });

  it("posts the invoice with the selected warehouse", async () => {
    render(
      <MemoryRouter>
        <InvoicesPage />
      </MemoryRouter>,
    );
    fireEvent.click((await screen.findAllByTitle("إجراءات أخرى"))[0]);
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل من مخزن…" }));
    const dialog = await screen.findByRole("dialog");
    const select = within(dialog).getByLabelText("مخزن الصرف");
    fireEvent.change(select, { target: { value: "5" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "ترحيل" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/retail/invoices/11/post/", { warehouse: 5 }),
    );
  });
});
