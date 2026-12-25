// ب39: شاشة الأطباء — الحالة الفاضية بلينك الموظفين، والتعديل يبعت الحقول
// الطبية للـendpoint الصح.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
    apiPut: vi.fn(),
    apiDelete: vi.fn(),
    apiPostNoBody: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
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
    roles: ["admin"],
    permissions: ["medical:view", "medical:edit"],
    loading: false,
    hasPerm: () => true,
    hasCompanyPerm: () => true,
  }),
}));

import { apiGet, apiPatch } from "../../api";
import DoctorsPage from "../medical/Doctors";
import AppointmentsPage from "../medical/Appointments";

const get = apiGet as unknown as ReturnType<typeof vi.fn>;
const patch = apiPatch as unknown as ReturnType<typeof vi.fn>;

const doctor = {
  id: 5,
  code: "DOC-1",
  full_name_ar: "د. سامي",
  full_name_en: "Dr Sami",
  is_doctor: true,
  medical_specialty: "باطنة",
  consultation_fee: "200.00",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  department: 2,
  department_name: "باطنة",
  phone: "0100",
  email: "doc@example.com",
  status: "active",
  visits_count: 7,
};

function renderPage() {
  return render(
    <MemoryRouter>
      <DoctorsPage />
    </MemoryRouter>,
  );
}

describe("شاشة الأطباء (ب39)", () => {
  beforeEach(() => {
    get.mockReset();
    patch.mockReset();
    patch.mockResolvedValue({});
  });

  it("shows the empty state with a link to the employees screen", async () => {
    get.mockResolvedValue([]);
    renderPage();
    expect(await screen.findByText("مفيش أطباء مسجلين.")).toBeTruthy();
    const link = screen.getByRole("link", { name: "فتح شاشة الموظفين" });
    expect(link.getAttribute("href")).toBe("/hr/employees");
  });

  it("lists doctors with their specialty and visits", async () => {
    get.mockImplementation((path: string) =>
      Promise.resolve(path.startsWith("/medical/doctors/") ? [doctor] : []),
    );
    renderPage();
    expect(await screen.findByText("د. سامي")).toBeTruthy();
    // «باطنة» تظهر مرتين: تخصصًا وعيادةً — المهم أنها في الصف.
    expect(screen.getAllByText("باطنة").length).toBeGreaterThan(0);
    expect(screen.getByText("7")).toBeTruthy();
  });

  it("saves the medical fields through the doctor endpoint", async () => {
    get.mockImplementation((path: string) =>
      Promise.resolve(path.startsWith("/medical/doctors/") ? [doctor] : []),
    );
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "تعديل" }));
    const specialty = await screen.findByLabelText("التخصص الطبي");
    fireEvent.change(specialty, { target: { value: "قلب" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ" }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith(
        "/medical/doctors/5/",
        expect.objectContaining({ medical_specialty: "قلب" }),
      ),
    );
  });

  it("reads the doctor picker from /medical/doctors, not from all employees", async () => {
    // ب39: قائمة اختيار الطبيب كانت كل الموظفين النشطين — ممرض يظهر كطبيب.
    get.mockResolvedValue([]);
    render(
      <MemoryRouter>
        <AppointmentsPage />
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(get.mock.calls.some(([path]) => String(path).startsWith("/medical/doctors/"))).toBe(true),
    );
    expect(get.mock.calls.some(([path]) => String(path).startsWith("/hr/employees/"))).toBe(false);
  });
});
