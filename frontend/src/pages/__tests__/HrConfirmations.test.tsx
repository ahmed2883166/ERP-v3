// S5: تأكيدات حركات مهمة العمل (سلفة، تسوية، رد/صرف الفرق)، تسجيل الجزاء،
// إصدار عرض الراتب، وتحقق العدد المطلوب.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() };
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
import BusinessTripsPage from "../hr/BusinessTrips";
import RecruitmentPage from "../hr/Recruitment";
import { EmployeeExtras } from "../hr/Employees";

const tripDraft = {
  id: 4,
  employee_name: "أحمد الموظف",
  destination: "الرياض",
  start_date: "2026-12-01",
  end_date: "2026-12-05",
  days: 5,
  daily_allowance: "200",
  currency_code: "SAR",
  exchange_rate: "13",
  allowance_total: "1000",
  allowance_total_base: "13000",
  advance_amount: "5000",
  status: "draft",
  actual_amount: null,
  actual_amount_base: null,
  difference_amount: null,
};
const tripSettled = {
  ...tripDraft,
  id: 6,
  status: "settled",
  actual_amount: "800",
  actual_amount_base: "10400",
  difference_amount: "-2400",
};

const employee = {
  id: 11,
  code: "E-11",
  full_name_ar: "أحمد الموظف",
  status: "active",
  company: 1,
  branch: 1,
};

describe("BusinessTripsPage — تأكيد حركات الخزينة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/hr/business-trips/")) return Promise.resolve([tripDraft, tripSettled]);
      if (path.includes("/treasury/accounts/")) return Promise.resolve([{ id: 2, name: "خزينة المهمات" }]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  const pickTreasury = async () => {
    render(
      <MemoryRouter initialEntries={["/hr/business-trips"]}>
        <BusinessTripsPage />
      </MemoryRouter>,
    );
    const select = await screen.findByRole("combobox", { name: /حساب الخزينة/ });
    fireEvent.change(select, { target: { value: "2" } });
  };

  it("لا تصرف السلفة عند إلغاء التأكيد وتصرفها بعده", async () => {
    await pickTreasury();
    vi.mocked(window.confirm).mockReturnValue(false);
    fireEvent.click(await screen.findByRole("button", { name: "صرف السلفة" }));
    expect(apiPost).not.toHaveBeenCalled();
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("5,000.00");
    expect(message).toContain("خزينة المهمات");

    vi.mocked(window.confirm).mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "صرف السلفة" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/hr/business-trips/4/pay-advance/", { treasury_account: 2 }),
    );
  }, 30000);

  it("لا تسوّي المهمة عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/hr/business-trips"]}>
        <BusinessTripsPage />
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByPlaceholderText(/الفعلي/), { target: { value: "800" } });
    fireEvent.click(screen.getAllByRole("button", { name: "تسوية" })[0]);
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("800.00");
  }, 30000);

  it("تؤكد رد فرق المهمة للموظف باسم الخزينة", async () => {
    await pickTreasury();
    vi.mocked(window.confirm).mockReturnValue(false);
    fireEvent.click(await screen.findByRole("button", { name: "استلام رد الفرق" }));
    expect(apiPost).not.toHaveBeenCalled();
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("2,400.00");
    expect(message).toContain("خزينة المهمات");
  }, 30000);
});

describe("EmployeeExtras — تأكيد تسجيل الجزاء", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("leave_balance")) {
        return Promise.resolve({ balances: { annual: { entitlement: "21", used: "0", remaining: "21" } } });
      }
      if (path.includes("end_of_service")) return Promise.resolve({ amount: "0" });
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  it("does not offer bonus or disciplinary creation without the create grant", async () => {
    render(<EmployeeExtras employee={employee as never} canCreate={false} canViewPayroll />);
    await waitFor(() => expect(apiGet).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "تسجيل المكافأة" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "تسجيل الجزاء" })).not.toBeInTheDocument();
  });

  it("لا يسجل الجزاء عند إلغاء التأكيد ويسجله بعده", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(<EmployeeExtras employee={employee as never} canCreate canViewPayroll />);
    fireEvent.change(await screen.findByLabelText("السبب *"), { target: { value: "تأخير متكرر" } });
    fireEvent.click(screen.getByRole("button", { name: "تسجيل الجزاء" }));
    expect(apiPost).not.toHaveBeenCalled();
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("تأخير متكرر");

    vi.mocked(window.confirm).mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "تسجيل الجزاء" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/hr/employee-disciplinary/", expect.any(Object)));
  }, 30000);
});

describe("RecruitmentPage — عرض الراتب والعدد المطلوب", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/hr/recruitment-requests/")) return Promise.resolve([]);
      if (path.includes("/core/branches/")) return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  it("يرفض العدد المطلوب صفر أو أقل قبل الإرسال", async () => {
    render(
      <MemoryRouter initialEntries={["/hr/recruitment/new"]}>
        <RecruitmentPage />
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByLabelText("العنوان *"), { target: { value: "محاسب" } });
    fireEvent.change(screen.getByLabelText("العدد المطلوب *"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء مسودة" }));
    await waitFor(() => expect(screen.getByText(/العدد المطلوب/)).toBeInTheDocument());
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);
});
