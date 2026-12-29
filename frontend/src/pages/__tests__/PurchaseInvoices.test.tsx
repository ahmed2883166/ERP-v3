import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPut: vi.fn(),
  };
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
let allowed: string[] | null = null;
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: (code: string) => allowed?.includes(code) ?? true }),
}));

import { apiGet, apiPost, apiPut } from "../../api";
import { pickSearchByLabel } from "../../test/pickers";
import PurchaseInvoicesPage from "../PurchaseInvoices";

// منتج حقيقي: له وحدة (شيكارة) وسعر شراء 120 وضريبة 14%.
const cement = {
  id: 11,
  name: "أسمنت بورتلاندي",
  unit: "شيكارة",
  purchase_price: "120",
  cost_price: "120",
  sale_price: "150",
  tax_rate: "14",
  tracking_mode: null,
};

const steel = {
  id: 12,
  name: "حديد تسليح",
  unit: "طن",
  purchase_price: "48000",
  cost_price: "48000",
  sale_price: "52000",
  tax_rate: "14",
  tracking_mode: null,
};

const mockedGet = vi.mocked(apiGet);
const mockedPost = vi.mocked(apiPost);
const mockedPut = vi.mocked(apiPut);

beforeEach(() => {
  allowed = null;
  mockedGet.mockReset();
  mockedPost.mockReset();
  mockedPost.mockResolvedValue({} as never);
  mockedPut.mockReset();
  mockedPut.mockResolvedValue({} as never);
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/treasury/accounts")) return Promise.resolve([
      { id: 9, name: "خزينة الفرع الرئيسي", kind: "CASH", branch: 1, is_active: true },
      { id: 10, name: "بنك الشركة", kind: "BANK", branch: null, is_active: true },
      { id: 20, name: "خزينة فرع القاهرة", kind: "CASH", branch: 2, is_active: true },
      { id: 21, name: "خزينة موقوفة", kind: "CASH", branch: 1, is_active: false },
    ] as never);
    if (path.startsWith("/purchasing/invoices/42/")) return Promise.resolve({
      id: 42, status: "DRAFT", invoice_date: "2026-12-01", supplier: 5, branch: 1,
      payment_method: "CASH", treasury_account: 10,
      lines: [{ product: 11, quantity: "3", unit_cost: 120, tax_rate: 14 }],
    } as never);
    if (path.startsWith("/retail/products")) return Promise.resolve([cement, steel] as never);
    if (path.startsWith("/core/branches")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }, { id: 2, name: "فرع القاهرة" }] as never);
    if (path.startsWith("/partners/suppliers")) return Promise.resolve([{ id: 5, name: "مورد الأسمنت" }] as never);
    if (path.startsWith("/currency/list")) {
      return Promise.resolve({
        base_currency: { id: 1, code: "EGP", name_ar: "جنيه" },
        currencies: [],
      } as never);
    }
    return Promise.resolve([] as never);
  });
});

function setup(route = "/purchasing/invoices/new") {
  const view = render(
    <MemoryRouter initialEntries={[route]}>
      <PurchaseInvoicesPage />
    </MemoryRouter>,
  );
  const rows = () => Array.from(view.container.querySelectorAll(".purchase-invoice-lines-table tbody tr")) as HTMLElement[];
  return { ...view, rows };
}

async function pickProduct(row: HTMLElement, productId: string) {
  const select = within(row).getAllByRole("combobox")[0] as HTMLSelectElement;
  fireEvent.change(select, { target: { value: productId } });
}

async function fillHeader() {
  await waitFor(() => expect(screen.getByLabelText(/المورد/)).toBeTruthy());
  // المورد بقى منتقي بحث: نكتب اسمه وننقر الخيار (مورد الأسمنت = ٥).
  pickSearchByLabel(/المورد/, "مورد الأسمنت");
  fireEvent.change(screen.getByLabelText(/الفرع/), { target: { value: "1" } });
}

const save = () => fireEvent.click(screen.getByRole("button", { name: /حفظ فاتورة الشراء/ }));

describe("فاتورة شراء: تحقق البنود قبل الحفظ", () => {
  it("يرفض كمية صفر ويسمّي السطر الأول ويمنع الحفظ", async () => {
    const { rows } = setup();
    await waitFor(() => expect(rows().length).toBe(1));
    await pickProduct(rows()[0], "11");
    await fillHeader();
    fireEvent.change(within(rows()[0]).getByLabelText("الكمية"), { target: { value: "0" } });
    save();
    await waitFor(() => expect(screen.getByText(/السطر 1: أدخل كمية أكبر من صفر/)).toBeTruthy());
    expect(mockedPost).not.toHaveBeenCalled();
  });

  it("يرفض سعرًا فاضيًا ويسمّي السطر الأول ويمنع الحفظ", async () => {
    const { rows } = setup();
    await waitFor(() => expect(rows().length).toBe(1));
    await pickProduct(rows()[0], "11");
    await fillHeader();
    fireEvent.change(within(rows()[0]).getByLabelText("الكمية"), { target: { value: "2" } });
    fireEvent.change(within(rows()[0]).getByLabelText("تكلفة الوحدة"), { target: { value: "" } });
    save();
    await waitFor(() => expect(screen.getByText(/السطر 1: أدخل سعرًا صحيحًا/)).toBeTruthy());
    expect(mockedPost).not.toHaveBeenCalled();
  });

  it("يسمّي السطر الخطأ لا الأول لما يكون العيب في السطر الثاني", async () => {
    const { rows } = setup();
    await waitFor(() => expect(rows().length).toBe(1));
    await pickProduct(rows()[0], "11");
    await fillHeader();
    fireEvent.change(within(rows()[0]).getByLabelText("الكمية"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: /إضافة سطر/ }));
    await waitFor(() => expect(rows().length).toBe(2));
    await pickProduct(rows()[1], "12");
    fireEvent.change(within(rows()[1]).getByLabelText("الكمية"), { target: { value: "0" } });
    save();
    await waitFor(() => expect(screen.getByText(/السطر 2: أدخل كمية أكبر من صفر/)).toBeTruthy());
    expect(screen.queryByText(/السطر 1:/)).toBeNull();
    expect(mockedPost).not.toHaveBeenCalled();
  });

  it("يعرض إجمالي قبل الضريبة والخصم وتفصيل الضريبة حسب النسبة والإجمالي النهائي", async () => {
    const { rows } = setup();
    await waitFor(() => expect(rows().length).toBe(1));
    await pickProduct(rows()[0], "11");
    await fillHeader();
    fireEvent.change(within(rows()[0]).getByLabelText("الكمية"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: /إضافة سطر/ }));
    await waitFor(() => expect(rows().length).toBe(2));
    await pickProduct(rows()[1], "11");
    fireEvent.change(within(rows()[1]).getByLabelText("الكمية"), { target: { value: "1" } });
    fireEvent.change(within(rows()[1]).getByLabelText("نسبة الضريبة"), { target: { value: "5" } });

    const summary = screen.getByLabelText("ملخص إجماليات فاتورة الشراء");
    expect(within(summary).getByText("الإجمالي قبل الضريبة")).toBeVisible();
    expect(within(summary).getByText("الخصم")).toBeVisible();
    expect(within(summary).getByText("الضريبة 5%")).toBeVisible();
    expect(within(summary).getByText("الضريبة 14%")).toBeVisible();
    expect(within(summary).getByText("إجمالي الضريبة")).toBeVisible();
    expect(within(summary).getByText("الإجمالي النهائي")).toBeVisible();
    expect(within(summary).getByText("536.40")).toBeVisible();
  });

  it("يحفظ بندًا صحيحًا بمنتج له وحدة وسعر ويرسل الكمية والتكلفة", async () => {
    const { rows } = setup();
    await waitFor(() => expect(rows().length).toBe(1));
    await pickProduct(rows()[0], "11");
    await fillHeader();
    fireEvent.change(within(rows()[0]).getByLabelText("الكمية"), { target: { value: "3" } });
    save();
    await waitFor(() => expect(mockedPost).toHaveBeenCalledTimes(1));
    const [path, body] = mockedPost.mock.calls[0] as [string, { lines: Record<string, unknown>[] }];
    expect(path).toBe("/purchasing/invoices/");
    expect(body.lines).toHaveLength(1);
    expect(body.lines[0]).toMatchObject({ product: 11, quantity: 3, unit_cost: 120, tax_rate: 14 });
  });
});


describe("فاتورة شراء: طريقة الدفع وحساب الخزينة", () => {
  const payment = () => screen.getByLabelText("طريقة الدفع");
  const treasury = () => screen.getByLabelText(/حساب الخزينة/);
  const setPayment = (value: string) => fireEvent.change(payment(), { target: { value } });

  async function newInvoice() {
    const { rows } = setup();
    await screen.findByRole("option", { name: /أسمنت بورتلاندي/ });
    await fillHeader();
    await pickProduct(rows()[0], "11");
  }

  it("يبدأ آجلًا بلا طلب حسابات ويرسل خزينة فارغة", async () => {
    await newInvoice();
    expect(payment()).toHaveValue("CREDIT");
    expect(screen.queryByLabelText(/حساب الخزينة/)).not.toBeInTheDocument();
    expect(mockedGet.mock.calls.some(([path]) => path.startsWith("/treasury/accounts"))).toBe(false);
    save();
    await waitFor(() => expect(mockedPost).toHaveBeenCalledWith("/purchasing/invoices/", expect.objectContaining({
      payment_method: "CREDIT", treasury_account: null,
    })));
  });

  it("يمنع النقدي بلا حساب ويرسل الحساب المختار دون ترحيل بعد فشل اختصار F9", async () => {
    await newInvoice();
    setPayment("CASH");
    await screen.findByRole("option", { name: "بنك الشركة" });
    expect(treasury()).toBeRequired();
    expect(mockedGet).toHaveBeenCalledWith("/treasury/accounts/?company=1", { branch: "1" });
    expect(screen.queryByRole("option", { name: "خزينة فرع القاهرة" })).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "خزينة موقوفة" })).not.toBeInTheDocument();
    save();
    fireEvent.keyDown(document.body, { key: "F9" });
    expect(mockedPost).not.toHaveBeenCalled();
    fireEvent.change(treasury(), { target: { value: "10" } });
    mockedPost.mockResolvedValue({ id: 42 } as never);
    save();
    await waitFor(() => expect(mockedPost).toHaveBeenCalledWith("/purchasing/invoices/", expect.objectContaining({
      payment_method: "CASH", treasury_account: 10,
    })));
    expect(mockedPost).toHaveBeenCalledTimes(1);
  });

  it("لا يحمل خزينة فرع قديم، ولا يرسل خزينة بعد الرجوع للآجل", async () => {
    await newInvoice();
    setPayment("CASH");
    await screen.findByRole("option", { name: "خزينة الفرع الرئيسي" });
    fireEvent.change(treasury(), { target: { value: "9" } });
    fireEvent.change(screen.getByLabelText(/الفرع/), { target: { value: "2" } });
    await screen.findByRole("option", { name: "خزينة فرع القاهرة" });
    expect(treasury()).toHaveValue("");
    expect(mockedGet).toHaveBeenCalledWith("/treasury/accounts/?company=1", { branch: "2" });
    fireEvent.change(treasury(), { target: { value: "20" } });
    setPayment("CREDIT");
    expect(screen.queryByLabelText(/حساب الخزينة/)).not.toBeInTheDocument();
    save();
    await waitFor(() => expect(mockedPost).toHaveBeenCalledWith("/purchasing/invoices/", expect.objectContaining({
      payment_method: "CREDIT", treasury_account: null,
    })));
  });

  it("يفتح المسودة النقدية بحسابها ويحافظ عليه عند الحفظ", async () => {
    setup("/purchasing/invoices/42/edit");
    await screen.findByRole("option", { name: "بنك الشركة" });
    expect(payment()).toHaveValue("CASH");
    expect(treasury()).toHaveValue("10");
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));
    await waitFor(() => expect(mockedPut).toHaveBeenCalledWith("/purchasing/invoices/42/", expect.objectContaining({
      payment_method: "CASH", treasury_account: 10,
    })));
  });
});

describe("Purchase invoice action column", () => {
  it("offers draft deletion to a user granted delete but not post or reverse", async () => {
    allowed = ["purchasing:view", "purchasing:delete"];
    mockedGet.mockImplementation((path: string) => path.startsWith("/purchasing/invoices") ? Promise.resolve([{
      id: 1, number: "PI-001", supplier_name: "مورد", invoice_date: "2026-12-01", status: "DRAFT", total: 100,
    }]) : Promise.resolve([]));
    render(<MemoryRouter initialEntries={["/purchasing/invoices"]}><PurchaseInvoicesPage /></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "تفاصيل" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "ترحيل" })).not.toBeInTheDocument();
    // قرار أحمد ٢٨/١٢: الصف زر أساسي واحد («تفاصيل») + «…» فيها الباقي.
    // «حذف المسودة» بقت جوّه القائمة — والصلاحية لسه محروسة: المستخدم
    // اللي معاه purchasing:delete بس يشوفها، ومش مكررة برّه.
    expect(screen.queryByRole("button", { name: "حذف المسودة" })).not.toBeInTheDocument();
    const more = await screen.findByRole("button", { name: "…" });
    fireEvent.click(more);
    const menu = document.querySelector(".row-actions-pop") as HTMLElement;
    expect(menu).not.toBeNull();
    const inMenu = within(menu).getByRole("button", { name: "حذف المسودة" });
    expect(inMenu).toBeVisible();
    expect(screen.getAllByRole("button", { name: "حذف المسودة" })).toHaveLength(1);
  });
});
