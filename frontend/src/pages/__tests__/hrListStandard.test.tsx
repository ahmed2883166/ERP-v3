// معيار التناسق على قوائم الموارد البشرية: شريط فلاتر موحّد، شارات حالة،
// خلايا أرقام بـ .num، وإجراءات الصف داخل RowActions بدل أزرار متجاورة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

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

import AttendancePage from "../hr/Attendance";
import LeavePage from "../hr/Leave";
import LoansPage from "../hr/Loans";
import SalaryIncreasesPage from "../hr/SalaryIncreases";

const employees = [
  { id: 1, code: "EMP-001", full_name_ar: "أحمد محمود السيد", status: "active" },
  { id: 2, code: "EMP-002", full_name_ar: "منى إبراهيم عبد الله", status: "active" },
];

const attendance = [
  {
    id: 1,
    employee: 1,
    employee_name: "أحمد محمود السيد",
    work_date: "2026-12-14",
    status: "present",
    worked_hours: 8,
    overtime_hours: 2,
    late_minutes: 0,
    friday_worked: false,
  },
];

const leave = [
  {
    id: 11,
    employee: 2,
    employee_name: "منى إبراهيم عبد الله",
    kind: "annual",
    start_date: "2026-12-20",
    end_date: "2026-12-24",
    days: 5,
    reason: "سفر العائلة",
    status: "pending",
  },
];

const loans = [
  {
    id: 21,
    employee: 1,
    employee_name: "أحمد محمود السيد",
    reference: "LN-2026-004",
    issue_date: "2026-09-01",
    principal: 24000,
    installment_count: 12,
    installment_amount: 2000,
    outstanding_balance: 14000,
    status: "active",
    disbursed_at: "2026-09-01T10:12:00Z",
  },
];

const decisions = [
  {
    id: 31,
    title: "زيادة سنوية يناير 2027",
    increase_type: "percent",
    value: "10",
    scope: "all",
    contract_type: "permanent",
    effective_year: 2027,
    effective_month: 1,
    status: "draft",
    lines: [{ id: 1, employee_name: "أحمد محمود السيد", previous_salary: "18000", new_salary: "19800" }],
  },
];

/** اعتراض الشبكة: شاشات القوائم تقرأ عبر hrApi → apiGet → fetch، فالتوقّف
 *  عند fetch يغطي المسار كله بلا استثناء أي دالة داخلية من الموك. */
function payload(url: string): unknown {
  if (url.includes("/hr/salary-increase-decisions/contract-types/")) {
    return { country: "EG", contract_types: [{ code: "permanent", name_ar: "دائم" }] };
  }
  if (url.includes("/hr/salary-increase-decisions/")) return decisions;
  if (url.includes("/hr/attendance/")) return attendance;
  if (url.includes("/hr/leave-requests/")) return leave;
  if (url.includes("/hr/employee-loans/")) return loans;
  if (url.includes("/hr/departments/")) return [];
  if (url.includes("/hr/employees/")) return employees;
  if (url.includes("/treasury/accounts/")) return [{ id: 1, name: "الخزينة الرئيسية" }];
  if (url.includes("/accounting/accounts/")) return [];
  return [];
}

function renderPage(node: React.ReactElement) {
  return render(<MemoryRouter>{node}</MemoryRouter>);
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      return new Response(JSON.stringify(payload(url)), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
});

describe("قوائم الموارد البشرية على معيار التناسق", () => {
  it("الحضور: شريط فلاتر موحّد + شارة حالة + خلايا أرقام + إجراءات الصف", async () => {
    renderPage(<AttendancePage />);
    await waitFor(() => expect(screen.getByText("أحمد محمود السيد")).toBeInTheDocument());

    // شريط الفلاتر الموحّد: بحث + عدّاد نتائج (بدل نموذج «تصفية» اليدوي)
    expect(screen.getByPlaceholderText("ابحث باسم الموظف…")).toBeInTheDocument();
    expect(screen.getByText(/عدد النتائج/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "تصفية" })).toBeNull();

    // الحالة شارة داخل الجدول لا نص خام (شيبس الفلتر فوق الجدول نص مستقل)
    const table = screen.getByRole("table");
    expect(within(table).getByText("حضور")).toHaveClass("badge");

    // ساعات العمل خلية رقمية
    expect(within(table).getByText("8")).toHaveClass("num");

    // إجراءات الصف داخل قائمة «…» وعمود الإجراءات بعنوان
    expect(screen.getByRole("columnheader", { name: "إجراءات" })).toBeInTheDocument();
    expect(screen.getByTitle("إجراءات أخرى")).toBeInTheDocument();
  });

  it("الحضور: البحث بالاسم يفلتر الصفوف", async () => {
    renderPage(<AttendancePage />);
    await waitFor(() => expect(screen.getByText("أحمد محمود السيد")).toBeInTheDocument());
    fireEvent.change(screen.getByPlaceholderText("ابحث باسم الموظف…"), { target: { value: "منى" } });
    expect(screen.queryByText("أحمد محمود السيد")).toBeNull();
  });

  it("الإجازات: شارة الحالة + الاعتماد كإجراء أساسي داخل RowActions", async () => {
    renderPage(<LeavePage />);
    await waitFor(() => expect(screen.getByText("منى إبراهيم عبد الله")).toBeInTheDocument());
    const table = screen.getByRole("table");
    expect(within(table).getByText("قيد المراجعة")).toHaveClass("badge");
    // الأيام نزلت سطر التفاصيل تحت الصف (٦ أعمدة في الصف الأساسي)،
    // والتفاصيل بقت عند الطلب: زر «التفاصيل» في منيو الصف بيفتحها.
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    fireEvent.click(screen.getByRole("button", { name: "التفاصيل" }));
    expect(screen.getByText(/الأيام:/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "اعتماد" })).toBeInTheDocument();
    expect(screen.getByTitle("إجراءات أخرى")).toBeInTheDocument();
  });

  it("السلف: جدول بكثافة واحدة (بلا dense) وعمود إجراءات واحد", async () => {
    renderPage(<LoansPage />);
    await waitFor(() => expect(screen.getByText("LN-2026-004")).toBeInTheDocument());
    const table = screen.getByRole("table");
    expect(table.className).not.toMatch(/\bdense\b/);
    expect(screen.getAllByRole("columnheader")).toHaveLength(6);
    expect(screen.getByRole("columnheader", { name: "إجراءات" })).toBeInTheDocument();
    expect(within(table).getByText("نشطة")).toHaveClass("badge");
  });

  it("قرارات الزيادة: الأسطر تُفتح في صف تفاصيل تحت الصف لا في خلية الإجراءات", async () => {
    renderPage(<SalaryIncreasesPage />);
    await waitFor(() => expect(screen.getByText("زيادة سنوية يناير 2027")).toBeInTheDocument());
    expect(within(screen.getByRole("table")).getByText("مسودة")).toHaveClass("badge");
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    // صف التفاصيل عند الطلب: «التفاصيل» بتفتحه، وبعدها «الأسطر» بتعرض البنود.
    fireEvent.click(await screen.findByRole("button", { name: "التفاصيل" }));
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "الأسطر (1)" }));
    expect(screen.getByText(/18,000\.00/)).toBeInTheDocument();
  });
});
