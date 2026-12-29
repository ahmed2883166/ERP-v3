// بند ١٥ (جرد ٢٣ ديسمبر): شاشتا التحصيل والسداد كانتا تبعتان
// {invoice, amount} فقط، والخادم يقبل amount_fc ويستخدمه لتقييم الجزء
// المسدد من الفاتورة الأجنبية. الاختبار يثبت أن الحقل يظهر للفاتورة
// الأجنبية، وإلزامي معها، ويُرسل في التخصيص.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPostNoBody: vi.fn(), apiDelete: vi.fn() };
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
  hasAnyPerm: (p: (code: string) => boolean, codes: string[]) => codes.some((c) => p(c)),
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet, apiPost } from "../../api";
import { pickSearchByLabel } from "../../test/pickers";
import CustomerReceiptsPage from "../CustomerReceipts";
import SupplierPaymentsPage from "../SupplierPayments";

const foreignInvoice = {
  id: 11,
  number: "INV-USD-1",
  invoice_date: "2026-12-20",
  status: "POSTED",
  total: 4800,
  total_fc: 100,
  currency: 9,
  remaining_amount: 4800,
  customer: 5,
  supplier: 7,
  lines: [],
};

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/currency/list/")) {
      return Promise.resolve({
        base_currency: { id: 1, code: "EGP", name_ar: "جنيه" },
        currencies: [{ id: 9, code: "USD", name_ar: "دولار" }],
      } as never);
    }
    if (path.startsWith("/partners/customers/")) {
      return Promise.resolve([{ id: 5, name: "عميل" }] as never);
    }
    if (path.startsWith("/partners/suppliers/")) {
      return Promise.resolve([{ id: 7, name: "مورّد" }] as never);
    }
    if (path.startsWith("/core/branches/")) {
      return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
    }
    if (path.startsWith("/treasury/accounts/")) {
      return Promise.resolve([{ id: 3, name: "البنك", kind: "BANK" }] as never);
    }
    if (path.startsWith("/retail/invoices/") || path.startsWith("/purchasing/invoices/")) {
      return Promise.resolve([foreignInvoice] as never);
    }
    return Promise.resolve([] as never);
  });
});

describe("المبلغ الأجنبي في تخصيص الفواتير", () => {
  it("إيصال العميل: الحقل يظهر للفاتورة الأجنبية ويُرسل مع التخصيص", async () => {
    vi.mocked(apiPost).mockResolvedValue({ id: 1 } as never);
    render(
      <MemoryRouter initialEntries={["/retail/receipts/new"]}>
        <CustomerReceiptsPage />
      </MemoryRouter>,
    );

    const form = (await screen.findByRole("button", { name: /حفظ|تسجيل|إنشاء/ })).closest("form")!;
    // العميل والخزينة بقوا منتقي بحث: كتابة الاسم ثم نقر الخيار.
    pickSearchByLabel(/العميل/, "عميل");
    fireEvent.change(screen.getByLabelText(/الفرع/), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText(/حساب الخزينة/), { target: { value: "3" } });

    // مربع اختيار الفاتورة داخل صفها (لا مربع «حفظ كمسودة» أسفل النموذج).
    const row = (await screen.findByText("INV-USD-1")).closest("tr")!;
    fireEvent.click(row.querySelector('input[type="checkbox"]') as HTMLInputElement);

    const fcInput = await screen.findByLabelText(/المبلغ الأجنبي للفاتورة INV-USD-1/);
    // الافتراضي = نصيب المتبقي بالأجنبي (١٠٠$ للمتبقي الكامل).
    expect((fcInput as HTMLInputElement).value).toBe("100.00");

    // بلا مبلغ أجنبي لا يُرسل الإيصال.
    fireEvent.change(fcInput, { target: { value: "" } });
    const amount = form.querySelector('input[type="number"]') as HTMLInputElement;
    fireEvent.change(amount, { target: { value: "4800" } });
    fireEvent.submit(form);
    await waitFor(() => expect(screen.getByText(/أدخل المبلغ الأجنبي/)).toBeTruthy());
    expect(vi.mocked(apiPost)).not.toHaveBeenCalled();

    fireEvent.change(fcInput, { target: { value: "100" } });
    fireEvent.submit(form);
    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(1));
    const body = vi.mocked(apiPost).mock.calls[0][1] as {
      allocations_input?: { invoice: number; amount: number; amount_fc: number | null }[];
    };
    expect(body.allocations_input?.[0]).toMatchObject({ invoice: 11, amount: 4800, amount_fc: 100 });
  });

  it("دفعة المورد: الحقل يظهر للفاتورة الأجنبية ويُرسل مع التخصيص", async () => {
    vi.mocked(apiPost).mockResolvedValue({ id: 1 } as never);
    render(
      <MemoryRouter initialEntries={["/purchasing/payments/new"]}>
        <SupplierPaymentsPage />
      </MemoryRouter>,
    );

    const form = (await screen.findByRole("button", { name: /حفظ|تسجيل|إنشاء/ })).closest("form")!;
    pickSearchByLabel(/المورد/, "مورّد");
    fireEvent.change(screen.getByLabelText(/الفرع/), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText(/حساب الخزينة/), { target: { value: "3" } });

    // مربع اختيار الفاتورة داخل صفها (لا مربع «حفظ كمسودة» أسفل النموذج).
    const row = (await screen.findByText("INV-USD-1")).closest("tr")!;
    fireEvent.click(row.querySelector('input[type="checkbox"]') as HTMLInputElement);

    const fcInput = await screen.findByLabelText(/المبلغ الأجنبي للفاتورة INV-USD-1/);
    expect((fcInput as HTMLInputElement).value).toBe("100.00");

    const amount = form.querySelector('input[type="number"]') as HTMLInputElement;
    fireEvent.change(amount, { target: { value: "4800" } });
    fireEvent.submit(form);

    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(1));
    const body = vi.mocked(apiPost).mock.calls[0][1] as {
      allocations_input?: { invoice: number; amount: number; amount_fc: number | null }[];
    };
    expect(body.allocations_input?.[0]).toMatchObject({ invoice: 11, amount: 4800, amount_fc: 100 });
  });
});
