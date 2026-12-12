// قسائم الرواتب والتحويل البنكي: عرض القسائم، معاينة المستبعدين،
// وتنزيل الملف البنكي من دورة معتمدة فقط.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiDownload: vi.fn(),
    apiUrl: (path: string) => `http://api.test/api${path}`,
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

import { apiGet, apiDownload } from "../../api";
import PayslipsPage from "../hr/Payslips";

const cycle = {
  id: 7,
  period_start: "2027-01-01",
  period_end: "2027-01-31",
  payment_date: "2027-02-05",
  status: "approved",
  status_display: "معتمدة",
};

const payslips = {
  company: {
    name: "شركة الاختبار",
    name_en: "",
    tax_number: "123-456",
    phone: "",
    address: "",
    country: "مصر",
    currency: "EGP",
    currency_symbol: "ج.م",
  },
  cycle: {
    id: 7,
    label: "2027-01 — دورة 7",
    period_start: "01/01/2027",
    period_end: "31/01/2027",
    payment_date: "05/02/2027",
    status: "approved",
    status_display: "معتمدة",
  },
  printed_at: "12/12/2026 12:00",
  payslips: [
    {
      employee: {
        id: 11,
        code: "E001",
        name: "أحمد محمد",
        name_en: "Ahmed",
        job: "محاسب",
        department: "المالية",
        branch: "الفرع الرئيسي",
        branch_address: "",
        hire_date: "01/01/2026",
        payment_method: "تحويل بنكي",
        payment_method_code: "bank",
        bank_name: "البنك الأهلي",
        bank_account: "EG380019000500000000263180002",
        bank_account_masked: "***************80002",
      },
      earnings: [{ code: "BASIC", name: "الراتب الأساسي", method: "أساسي", amount: "12,000.00" }],
      deductions: [{ code: "INS", name: "تأمينات", method: "تأمينات", amount: "1,000.00" }],
      employer_share: [],
      totals: {
        basic: "12,000.00",
        earnings: "12,000.00",
        deductions: "1,000.00",
        net: "11,000.00",
        employer_share: "0.00",
        company_cost: "12,000.00",
      },
      net_value: "11000.00",
      loan_deducted: "",
      loan_remaining: "0.00",
      loan_remaining_value: "0.00",
      has_loan: false,
    },
  ],
};

const bankPreview = {
  cycle: { id: 7, label: "2027-01 — دورة 7", status: "approved", status_display: "معتمدة" },
  rows: [
    {
      cycle_number: 7,
      cycle_period: "01/01/2027 - 31/01/2027",
      employee_code: "E001",
      employee_name: "أحمد محمد",
      employee_name_en: "Ahmed",
      branch: "الفرع الرئيسي",
      bank_name: "البنك الأهلي",
      reference: "EG380019000500000000263180002",
      reference_type: "IBAN صالح",
      amount: "11,000.00",
      amount_value: "11000.00",
      currency: "EGP",
    },
  ],
  problems: [{ employee_code: "E002", employee_name: "سارة علي", reason: "خانتا التحقق غير صحيحتين (فحص mod-97)" }],
  count: 1,
  total: "11,000.00",
  currency: "EGP",
};

describe("PayslipsPage", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiDownload).mockReset();
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/payslips/")) return Promise.resolve(payslips as never);
      if (path.includes("/bank-file/")) return Promise.resolve(bankPreview as never);
      return Promise.resolve([cycle] as never);
    });
  });

  it("يعرض قسيمة كل موظف بصافي المستحق", async () => {
    render(<PayslipsPage />);
    await waitFor(() => expect(screen.getAllByText("أحمد محمد").length).toBeGreaterThan(0));
    expect(screen.getAllByText("11,000.00").length).toBeGreaterThan(0);
    expect(screen.getByText(/عدد القسائم: 1/)).toBeTruthy();
  });

  it("يعرض المستبعدين من الملف البنكي وأسبابهم", async () => {
    render(<PayslipsPage />);
    await waitFor(() => expect(screen.getAllByText("سارة علي").length).toBeGreaterThan(0));
    expect(screen.getByText(/mod-97/)).toBeTruthy();
  });

  it("ينزّل ملف Excel من دورة معتمدة", async () => {
    render(<PayslipsPage />);
    await waitFor(() => expect(screen.getByText("تنزيل Excel")).toBeTruthy());
    const button = screen.getByText("تنزيل Excel") as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    button.click();
    await waitFor(() => expect(apiDownload).toHaveBeenCalledTimes(1));
    expect(vi.mocked(apiDownload).mock.calls[0][0]).toContain("/bank-file/?file=xlsx");
  });

  it("يمنع تنزيل الملف قبل اعتماد الدورة", async () => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/payslips/")) return Promise.resolve(payslips as never);
      if (path.includes("/bank-file/")) return Promise.resolve(bankPreview as never);
      return Promise.resolve([{ ...cycle, status: "calculated", status_display: "تم الاحتساب" }] as never);
    });
    render(<PayslipsPage />);
    await waitFor(() => expect(screen.getByText("تنزيل Excel")).toBeTruthy());
    const button = screen.getByText("تنزيل Excel") as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/يُحمَّل|يُنزّل من دورة معتمدة|يُنزّل/)).toBeTruthy();
  });
});
