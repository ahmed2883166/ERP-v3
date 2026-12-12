// قائمة الموظفين بنمط Muse: كروت إحصائية، تبويبات حالة، أفاتار،
// ترقيم صفحات (٨ في الصفحة) — كلها على بيانات حقيقية من الـAPI.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiDownload: vi.fn(),
    apiPost: vi.fn(),
    companyIdOf: () => 1,
    hrApi: {
      ...original.hrApi,
      employees: { list: vi.fn(), remove: vi.fn(), get: vi.fn() },
      departments: { list: vi.fn() },
      jobPositions: { list: vi.fn() },
      payrollComponents: { list: vi.fn() },
    },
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

import { apiGet, apiDownload, hrApi } from "../../api";
import EmployeesPage from "../hr/Employees";

const names = [
  "محمد أحمد",
  "فاطمة إبراهيم",
  "علي محمود",
  "سارة خالد",
  "أحمد سمير",
  "هالة عبد الفتاح",
  "ياسر محمد",
  "نادية فؤاد",
  "إسلام رجب",
  "دعاء صلاح",
  "كريم عاطف",
  "منى إبراهيم",
  "حسام الدين",
  "أمينة يوسف",
  "طارق عبد الحكيم",
];

function employee(index: number, status = "ACTIVE") {
  return {
    id: index + 1,
    code: `EMP-000${index + 1}`,
    full_name_ar: names[index],
    full_name_en: "",
    branch: 1,
    branch_name: "الفرع الرئيسي",
    department: null,
    department_name: null,
    position: null,
    position_name: null,
    hire_date: "2022-01-01",
    basic_salary: 10000 + index,
    currency: 1,
    status,
  };
}

const allEmployees = names.map((_, i) => employee(i));

function renderList() {
  return render(
    <MemoryRouter initialEntries={["/hr/employees"]}>
      <EmployeesPage />
    </MemoryRouter>,
  );
}

describe("قائمة الموظفين بنمط Muse", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockResolvedValue([] as never);
    vi.mocked(hrApi.departments.list).mockResolvedValue([] as never);
    vi.mocked(hrApi.jobPositions.list).mockResolvedValue([] as never);
    vi.mocked(hrApi.payrollComponents.list).mockResolvedValue([] as never);
    vi.mocked(hrApi.employees.list).mockResolvedValue(allEmployees as never);
    vi.mocked(apiDownload).mockResolvedValue(undefined as never);
  });

  it("يعرض كروت الإحصاء وثمانية صفوف فقط مع ترقيم الصفحات", async () => {
    renderList();
    await waitFor(() => expect(screen.getByText("محمد أحمد")).toBeInTheDocument());

    const stats = document.querySelectorAll(".list-stat-value");
    expect([...stats].map((el) => el.textContent)).toEqual(["15", "15", "0"]);
    expect(screen.getByText("عرض 1 إلى 8 من 15")).toBeInTheDocument();
    expect(screen.getByText("نادية فؤاد")).toBeInTheDocument();
    // التاسع في الصفحة الثانية لا الأولى.
    expect(screen.queryByText("إسلام رجب")).not.toBeInTheDocument();
  });

  it("الصفحة الثانية تعرض بقية الموظفين", async () => {
    renderList();
    await waitFor(() => expect(screen.getByText("محمد أحمد")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "الصفحة 2" }));
    await waitFor(() => expect(screen.getByText("إسلام رجب")).toBeInTheDocument());
    expect(screen.getByText("عرض 9 إلى 15 من 15")).toBeInTheDocument();
    expect(screen.queryByText("محمد أحمد")).not.toBeInTheDocument();
  });

  it("تبويب موقوف يعرض رسالة لا يوجد داخل الجدول", async () => {
    renderList();
    await waitFor(() => expect(screen.getByText("محمد أحمد")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("tab", { name: "موقوف" }));
    await waitFor(() =>
      expect(screen.getByText("لا يوجد موظفون مطابقون لهذا الفلتر.")).toBeInTheDocument(),
    );
  });

  it("يعرض أفاتار بحرف الاسم الأول وشارة حالة بنقطة", async () => {
    renderList();
    await waitFor(() => expect(screen.getByText("محمد أحمد")).toBeInTheDocument());

    const row = screen.getByText("محمد أحمد").closest("tr") as HTMLElement;
    expect(within(row).getByText("م")).toHaveClass("avatar");
    expect(within(row).getByText("EMP-0001")).toBeInTheDocument();
    expect(within(row).getByText("نشط")).toHaveClass("badge-dot");
  });

  it("زر تصدير Excel ينادي ملف التصدير بنفس البحث", async () => {
    renderList();
    await waitFor(() => expect(screen.getByText("محمد أحمد")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "تصدير Excel" }));
    await waitFor(() => expect(apiDownload).toHaveBeenCalledTimes(1));
    expect(vi.mocked(apiDownload).mock.calls[0][0]).toContain("/hr/employees/export/");
    expect(vi.mocked(apiDownload).mock.calls[0][0]).toContain("company=1");
  });
});
