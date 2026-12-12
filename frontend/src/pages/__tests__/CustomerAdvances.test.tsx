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
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet, apiPost, apiPostNoBody } from "../../api";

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
};

describe("CustomerAdvancesPage — الدفعات المقدمة", { timeout: 60000 }, () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/retail/customer-advances/")) return Promise.resolve([advance]);
      if (path.includes("/retail/products/")) return Promise.resolve([]);
      if (path.includes("/core/branches/")) return Promise.resolve([{ id: 1, name: "الرئيسي" }]);
      if (path.includes("/partners/customers/"))
        return Promise.resolve([{ id: 1, name: "عميل اختبار" }]);
      if (path.includes("/partners/suppliers/")) return Promise.resolve([]);
      if (path.includes("/treasury/accounts/"))
        return Promise.resolve([{ id: 1, name: "الخزينة", kind: "CASH" }]);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
    vi.mocked(apiPost).mockResolvedValue(advance);
    vi.mocked(apiPostNoBody).mockResolvedValue(advance);
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  // شاشتان: القائمة فيها الجدول والإجراءات، و/new فيها الفورم.
  async function renderPage(route = "/retail/customer-advances") {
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
      await waitFor(() => expect(screen.getByText("ADV-0007")).toBeInTheDocument());
    }
  }

  it("إنشاء دفعة مقدمة ينادي API بالجسم الصحيح", async () => {
    await renderPage("/retail/customer-advances/new");
    fireEvent.change(screen.getByLabelText(/العميل/), { target: { value: "1" } });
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
    fireEvent.click(screen.getByRole("button", { name: "اعتراف بالإيراد" }));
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
    fireEvent.click(screen.getByRole("button", { name: "عكس الاعتراف" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith(
        "/retail/customer-advances/7/recognitions/11/reverse/",
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "عكس الدفعة" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/retail/customer-advances/7/reverse/"),
    );
  });
});
