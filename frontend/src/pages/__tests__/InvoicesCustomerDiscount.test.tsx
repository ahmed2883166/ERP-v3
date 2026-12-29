import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, branch: 1 },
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
import { pickSearchByLabel, pickSearchOption } from "../../test/pickers";
import InvoicesPage from "../Invoices";

let partnerDiscount = { discount_percent: "10", discount_fixed: "25" };
const mockedGet = vi.mocked(apiGet);
const mockedPost = vi.mocked(apiPost);

beforeEach(() => {
  partnerDiscount = { discount_percent: "10", discount_fixed: "25" };
  mockedGet.mockReset();
  mockedPost.mockReset();
  mockedPost.mockResolvedValue({} as never);
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/partners/customers")) return Promise.resolve([{
      id: 17, name: "عميل تجريبي", ...partnerDiscount, payment_term: null, credit_limit: "0", outstanding: "0",
    }] as never);
    if (path.startsWith("/retail/products")) return Promise.resolve([{
      id: 23, name: "منتج تجريبي", sale_price: "1250.00", tax_rate: "14", tracking_mode: null,
    }] as never);
    if (path.startsWith("/price_lists/price-lists/resolve")) return Promise.resolve({ price: "1250.00" } as never);
    if (path.startsWith("/currency/list")) return Promise.resolve({
      base_currency: { id: 1, code: "EGP", name_ar: "جنيه مصري" }, currencies: [],
    } as never);
    if (path.startsWith("/core/branches")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي", company: 1 }] as never);
    if (path.startsWith("/treasury/accounts")) return Promise.resolve([{ id: 9, name: "الخزينة الرئيسية", kind: "CASH" }] as never);
    if (path.startsWith("/core/companies/")) return Promise.resolve({ id: 1, name: "شركة تجريبية" } as never);
    if (path.startsWith("/retail/stock")) return Promise.resolve([{ product: 23, quantity: "10" }] as never);
    return Promise.resolve([] as never);
  });
});

function setup() {
  const view = render(
    <MemoryRouter initialEntries={["/retail/invoices/new"]}>
      <InvoicesPage />
    </MemoryRouter>,
  );
  // سطر خصم الفاتورة صف داخل tbody لكنه ليس بندًا: لا يُحسب ضمن السطور.
  const rows = () => Array.from(
    view.container.querySelectorAll(".invoice-lines-table tbody tr:not(.invoice-discount-row)"),
  ) as HTMLElement[];
  return { ...view, rows };
}

async function prepareInvoice(rows: () => HTMLElement[]) {
  await waitFor(() => expect(rows().length).toBe(1));
  // العميل بقى منتقي بحث: نكتب اسمه وننقر الخيار (عميل تجريبي = ١٧).
  pickSearchByLabel("العميل", "عميل تجريبي");
  fireEvent.change(screen.getByLabelText("الفرع"), { target: { value: "1" } });
  // الصنف كمان بقى منتقي بحث داخل خلية السطر.
  pickSearchOption(within(rows()[0]).getByLabelText("المنتج"), "منتج تجريبي");
  fireEvent.change(within(rows()[0]).getByLabelText("الكمية"), { target: { value: "3" } });
  await waitFor(() => expect((within(rows()[0]).getByLabelText("السعر") as HTMLInputElement).value).toBe("1250"));
  // خصم العميل الافتراضي يملأ خانة الخصم الواحدة: النسبة أولًا وإلا المبلغ.
  const expectedDefault = Number(partnerDiscount.discount_percent) > 0
    ? partnerDiscount.discount_percent
    : partnerDiscount.discount_fixed;
  await waitFor(() =>
    expect((screen.getByLabelText("قيمة الخصم") as HTMLInputElement).value).toBe(expectedDefault),
  );
}

describe("فاتورة البيع: خصم العميل", () => {
  it("يعرض خصم العميل في سطر الخصم داخل الجدول، ويحدّث الإجمالي ويرسل مبلغ الخصم الصريح", async () => {
    const { rows } = setup();
    await prepareInvoice(rows);
    // الخصم الواحد: خانة في جدول البنود، ونوعها نسبة لأن العميل خصمه نسبة.
    expect((screen.getByLabelText("نوع الخصم") as HTMLSelectElement).value).toBe("PERCENT");
    expect(screen.queryByLabelText("خصم العميل %")).toBeNull();
    expect(screen.queryByLabelText("خصم العميل مبلغ ثابت")).toBeNull();
    fireEvent.change(screen.getByLabelText("قيمة الخصم"), { target: { value: "5" } });
    const summary = screen.getByLabelText("ملخص إجماليات الفاتورة");
    expect(within(summary).getByText("الخصم")).toBeTruthy();
    expect(summary.textContent).toContain("187.50");
    expect(summary.textContent).toContain("4,061.25");

    fireEvent.click(screen.getByRole("button", { name: "حفظ الفاتورة" }));
    await waitFor(() => expect(mockedPost).toHaveBeenCalledTimes(1));
    const body = mockedPost.mock.calls[0]?.[1] as Record<string, unknown>;
    expect(body.discount_total).toBe(187.5);
    expect(body.wht_rate).toBe(0);
  });

  it("يبقي خصم العميل الافتراضي للخادم إذا لم يعدّل المستخدم الحقل", async () => {
    const { rows } = setup();
    await prepareInvoice(rows);
    const summary = screen.getByLabelText("ملخص إجماليات الفاتورة");
    expect(summary.textContent).toContain("375.00");
    fireEvent.click(screen.getByRole("button", { name: "حفظ الفاتورة" }));
    await waitFor(() => expect(mockedPost).toHaveBeenCalledTimes(1));
    const body = mockedPost.mock.calls[0]?.[1] as Record<string, unknown>;
    expect(body).not.toHaveProperty("discount_total");
  });

  it("يستخدم المبلغ عند غياب نسبة العميل، ولا يخلطه بخصم المنبع", async () => {
    partnerDiscount = { discount_percent: "0", discount_fixed: "25" };
    const { rows } = setup();
    await prepareInvoice(rows);
    expect((screen.getByLabelText("نوع الخصم") as HTMLSelectElement).value).toBe("AMOUNT");
    fireEvent.change(screen.getByLabelText("قيمة الخصم"), { target: { value: "40" } });
    fireEvent.change(screen.getByLabelText("طريقة الدفع"), { target: { value: "CREDIT" } });
    fireEvent.change(screen.getByLabelText(/خصم المنبع/), { target: { value: "2" } });
    const summary = screen.getByLabelText("ملخص إجماليات الفاتورة");
    expect(summary.textContent).toContain("40.00");
    expect(summary.textContent).toContain("4,229.40");

    fireEvent.click(screen.getByRole("button", { name: "حفظ الفاتورة" }));
    await waitFor(() => expect(mockedPost).toHaveBeenCalledTimes(1));
    const body = mockedPost.mock.calls[0]?.[1] as Record<string, unknown>;
    expect(body.discount_total).toBe(40);
    expect(body.wht_rate).toBe(2);
  });
});
