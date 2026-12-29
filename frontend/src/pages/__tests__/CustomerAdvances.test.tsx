import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import CustomerAdvancesPage from "../CustomerAdvances";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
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
const perms = { audit: true };
vi.mock("../../permissions", () => ({
  hasAnyPerm: (p: (code: string) => boolean, codes: string[]) => codes.some((c) => p(c)),
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: (perm: string) => (perm === "audit:view" ? perms.audit : true),
  }),
}));

import { apiGet, apiPost, apiPostNoBody } from "../../api";
import { pickSearchByLabel } from "../../test/pickers";

const advance = {
  id: 7,
  number: "ADV-0007",
  branch: 1,
  branch_name: "الرئيسي",
  customer: 1,
  customer_name: "عميل اختبار",
  treasury_account: 1,
  treasury_account_name: "الخزينة",
  advance_date: "2026-12-01",
  amount: 5000,
  recognized_amount: 2000,
  allocated_amount: 0,
  refunded_amount: 0,
  remaining_amount: 3000,
  status: "PARTIALLY_RECOGNIZED",
  notes: "",
  recognitions: [
    {
      id: 11,
      amount: 2000,
      recognition_date: "2026-12-05",
      revenue_account_code: "4000",
      reversed: false,
      notes: "",
    },
  ],
  allocations: [],
  refunds: [],
};

/** دفعة عليها تخصيص ورد قائمان — لاختبار العكس من قسم التفاصيل. */
const advanceWithLinks = {
  ...advance,
  id: 8,
  number: "ADV-0008",
  amount: 10000,
  recognized_amount: 0,
  allocated_amount: 4000,
  refunded_amount: 1000,
  remaining_amount: 5000,
  status: "PARTIALLY_REFUNDED",
  recognitions: [],
  allocations: [
    {
      id: 21,
      invoice: 9,
      invoice_number: "INV-0009",
      amount: 4000,
      allocation_date: "2026-12-06",
      reversed: false,
      notes: "",
    },
  ],
  refunds: [
    {
      id: 31,
      treasury_account: 1,
      treasury_account_name: "الخزينة",
      amount: 1000,
      refund_date: "2026-12-07",
      reversed: false,
      notes: "",
    },
  ],
};

const openInvoices = [
  {
    id: 9,
    number: "INV-0009",
    invoice_date: "2026-12-03",
    status: "POSTED",
    payment_method: "CREDIT",
    total: 9000,
    remaining_amount: 4200,
    lines: [],
  },
];

/** سجل تدقيق الدفعة — التخصيص اليدوي حدث يستحق أن يُقرأ باسم صاحبه. */
const auditEntries = [
  {
    id: 501,
    user: 1,
    user_name: "مدير النظام",
    action: "allocate",
    action_label: "تخصيص على فاتورة",
    resource_type: "customer_advance",
    object_id: 8,
    label: "ADV-0008",
    details: {},
    created_at: "2026-12-15T10:30:00+02:00",
  },
];

describe("CustomerAdvancesPage — الدفعات المقدمة", { timeout: 60000 }, () => {
  let list: unknown[] = [advance];
  /** هل موديول الخدمات مفعّل للشركة في هذا الاختبار؟ */
  let servicesActive = false;

  beforeEach(() => {
    vi.clearAllMocks();
    perms.audit = true;
    list = [advance];
    servicesActive = false;
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/audit/logs/")) return Promise.resolve(auditEntries);
      if (path.includes("/retail/invoices/")) return Promise.resolve(openInvoices);
      if (path.includes("/retail/customer-advances/")) return Promise.resolve(list);
      if (path.includes("/retail/products/")) return Promise.resolve([]);
      if (path.includes("/core/branches/")) return Promise.resolve([{ id: 1, name: "الرئيسي" }]);
      if (path.includes("/partners/customers/"))
        return Promise.resolve([{ id: 1, name: "عميل اختبار" }]);
      if (path.includes("/partners/suppliers/")) return Promise.resolve([]);
      if (path.includes("/modules/available/"))
        return Promise.resolve([
          { code: "retail", is_active: true },
          { code: "services", is_active: servicesActive },
        ]);
      if (path.includes("/treasury/accounts/"))
        return Promise.resolve([{ id: 1, name: "الخزينة", kind: "CASH" }]);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
    vi.mocked(apiPost).mockResolvedValue(advance);
    vi.mocked(apiPostNoBody).mockResolvedValue(advance);
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  // شاشتان: القائمة فيها الجدول والإجراءات، و/new فيها الفورم.
  async function renderPage(route = "/retail/customer-advances", expected = "ADV-0007") {
    render(
      <MemoryRouter initialEntries={[route]}>
        <CustomerAdvancesPage />
      </MemoryRouter>,
    );
    if (route.endsWith("/new")) {
      // شاشة الإنشاء: ننتظر الفورم نفسه لا جدول القائمة.
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "حفظ الدفعة المقدمة" })).toBeInTheDocument(),
      );
    } else {
      await waitFor(() => expect(screen.getByText(expected)).toBeInTheDocument());
    }
  }

  /** إجراءات الصف في قائمة «⋯» — تُفتح ثم يُنقر البند المطلوب. */
  function openRowAction(item: string) {
    fireEvent.click(screen.getByRole("button", { name: "إجراءات" }));
    fireEvent.click(screen.getByRole("button", { name: item }));
  }

  it("إنشاء دفعة مقدمة ينادي API بالجسم الصحيح", async () => {
    await renderPage("/retail/customer-advances/new");
    // العميل بقى منتقي بحث: كتابة الاسم ثم نقر الخيار.
    pickSearchByLabel(/العميل/, "عميل اختبار");
    fireEvent.change(screen.getByLabelText(/الفرع/), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText(/حساب الخزينة/), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText(/^المبلغ/), { target: { value: "5000" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ الدفعة المقدمة" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const [path, payload] = vi.mocked(apiPost).mock.calls[0] as [string, Record<string, unknown>];
    expect(path).toBe("/retail/customer-advances/");
    expect(payload).toMatchObject({
      company: 1,
      branch: 1,
      customer: 1,
      treasury_account: 1,
      amount: 5000,
    });
  });

  it("الاعتراف بالإيراد ينادي إجراء recognize بالمتبقي افتراضيًا", async () => {
    await renderPage();
    openRowAction("اعتراف بالإيراد");
    const amountInput = screen.getByLabelText(/مبلغ الاعتراف/) as HTMLInputElement;
    expect(amountInput.value).toBe("3000");
    fireEvent.change(amountInput, { target: { value: "1200" } });
    fireEvent.click(screen.getByRole("button", { name: "تأكيد الاعتراف" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const [path, payload] = vi.mocked(apiPost).mock.calls[0] as [string, Record<string, unknown>];
    expect(path).toBe("/retail/customer-advances/7/recognize/");
    expect(payload).toMatchObject({ amount: 1200, revenue_account_code: "4000" });
  });

  it("عكس الدفعة وعكس الاعتراف يناديان إجراءاتهما", async () => {
    await renderPage();
    // صف التفاصيل بقى عند الطلب: زر «التفاصيل» في منيو الصف يفتحه.
    openRowAction("التفاصيل");
    fireEvent.click(screen.getByRole("button", { name: "عكس الاعتراف" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith(
        "/retail/customer-advances/7/recognitions/11/reverse/",
      ),
    );
    openRowAction("عكس الدفعة");
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/retail/customer-advances/7/reverse/"),
    );
  });

  it("التخصيص على فاتورة: يجلب فواتير العميل ويقترح الأقل من متبقي الدفعة والفاتورة", async () => {
    await renderPage();
    openRowAction("تخصيص يدوي");
    await waitFor(() =>
      expect(apiGet).toHaveBeenCalledWith(
        expect.stringContaining("/retail/invoices/?company=1&customer=1&status=POSTED"),
      ),
    );
    const invoiceSelect = screen.getByLabelText(/الفاتورة/) as HTMLSelectElement;
    await waitFor(() => expect(invoiceSelect.options.length).toBeGreaterThan(1));
    fireEvent.change(invoiceSelect, { target: { value: "9" } });
    const amountInput = screen.getByLabelText(/مبلغ التخصيص/) as HTMLInputElement;
    // متبقي الدفعة 3000 أقل من متبقي الفاتورة 4200.
    expect(amountInput.value).toBe("3000");
    fireEvent.click(screen.getByRole("button", { name: "تأكيد التخصيص" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const [path, payload] = vi.mocked(apiPost).mock.calls[0] as [string, Record<string, unknown>];
    expect(path).toBe("/retail/customer-advances/7/allocate/");
    expect(payload).toMatchObject({ invoice: 9, amount: 3000 });
  });

  it("التخصيص يرفض مبلغًا أكبر من متبقي الدفعة قبل الإرسال", async () => {
    await renderPage();
    openRowAction("تخصيص يدوي");
    const invoiceSelect = screen.getByLabelText(/الفاتورة/) as HTMLSelectElement;
    await waitFor(() => expect(invoiceSelect.options.length).toBeGreaterThan(1));
    fireEvent.change(invoiceSelect, { target: { value: "9" } });
    fireEvent.change(screen.getByLabelText(/مبلغ التخصيص/), { target: { value: "5000" } });
    fireEvent.click(screen.getByRole("button", { name: "تأكيد التخصيص" }));
    expect(
      await screen.findByText("مبلغ التخصيص أكبر من المتبقي من الدفعة المقدمة."),
    ).toBeInTheDocument();
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("الرد للعميل ينادي refund بسقف الرصيد غير المستهلك", async () => {
    await renderPage();
    openRowAction("رد للعميل");
    const amountInput = screen.getByLabelText(/مبلغ الرد/) as HTMLInputElement;
    expect(amountInput.value).toBe("3000");
    fireEvent.change(amountInput, { target: { value: "1200" } });
    fireEvent.click(screen.getByRole("button", { name: "تأكيد الرد" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const [path, payload] = vi.mocked(apiPost).mock.calls[0] as [string, Record<string, unknown>];
    expect(path).toBe("/retail/customer-advances/7/refund/");
    expect(payload).toMatchObject({ amount: 1200, treasury_account: 1 });
  });

  it("الرد يرفض مبلغًا أكبر من الرصيد غير المستهلك قبل الإرسال", async () => {
    await renderPage();
    openRowAction("رد للعميل");
    fireEvent.change(screen.getByLabelText(/مبلغ الرد/), { target: { value: "9000" } });
    fireEvent.click(screen.getByRole("button", { name: "تأكيد الرد" }));
    expect(
      await screen.findByText("مبلغ الرد أكبر من الرصيد غير المستهلك من الدفعة المقدمة."),
    ).toBeInTheDocument();
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("عكس التخصيص وعكس الرد من قسم التفاصيل يناديان مساريهما", async () => {
    list = [advanceWithLinks];
    await renderPage("/retail/customer-advances", "ADV-0008");
    openRowAction("التفاصيل");
    const reverseButtons = screen.getAllByRole("button", { name: "عكس" });
    expect(reverseButtons).toHaveLength(2);
    fireEvent.click(reverseButtons[0]);
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith(
        "/retail/customer-advances/8/allocations/21/reverse/",
      ),
    );
    fireEvent.click(screen.getAllByRole("button", { name: "عكس" })[1]);
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/retail/customer-advances/8/refunds/31/reverse/"),
    );
  });

  it("سجل التدقيق يظهر في التفاصيل بحدث الدفعة نفسه", async () => {
    list = [advanceWithLinks];
    await renderPage("/retail/customer-advances", "ADV-0008");
    openRowAction("التفاصيل");
    expect(await screen.findByText("سجل التدقيق")).toBeInTheDocument();
    await waitFor(() =>
      expect(apiGet).toHaveBeenCalledWith("/audit/logs/?resource_type=customer_advance&object_id=8"),
    );
    // الحدث يظهر بعنوانه واسم صاحبه لا بمعرّف خام.
    expect(await screen.findByText(/تخصيص على فاتورة/)).toBeInTheDocument();
    expect(screen.getByText(/مدير النظام/)).toBeInTheDocument();
  });

  it("شركة موديول الخدمات متوقف عندها: الشاشة تفتح ولا نطلب عقود الخدمة", async () => {
    // العيب المبلَّغ: الشاشة كانت تطلب /services/contracts/ دائمًا فيرد السيرفر
    // 403 «وحدة الخدمات غير مفعّلة» — تحذير على شاشة ليست من الخدمات.
    servicesActive = false;
    await renderPage("/retail/customer-advances/new");
    expect(apiGet).not.toHaveBeenCalledWith(expect.stringContaining("/services/contracts/"));
    expect(screen.queryByText("عقد الخدمة")).toBeNull();
    expect(screen.getByRole("button", { name: "حفظ الدفعة المقدمة" })).toBeInTheDocument();
  });

  it("شركة موديول الخدمات مفعّل عندها: حقل عقد الخدمة يظهر وتُطلب العقود", async () => {
    servicesActive = true;
    await renderPage("/retail/customer-advances/new");
    await waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining("/services/contracts/")));
    expect(await screen.findByText("عقد الخدمة")).toBeInTheDocument();
  });

  it("بلا صلاحية audit:view لا يُطلب السجل ولا يُعرض", async () => {
    perms.audit = false;
    list = [advanceWithLinks];
    await renderPage("/retail/customer-advances", "ADV-0008");
    openRowAction("التفاصيل");
    expect(screen.getByText("التخصيصات على الفواتير")).toBeInTheDocument();
    expect(screen.queryByText("سجل التدقيق")).toBeNull();
    expect(apiGet).not.toHaveBeenCalledWith(expect.stringContaining("/audit/logs/"));
  });
});
