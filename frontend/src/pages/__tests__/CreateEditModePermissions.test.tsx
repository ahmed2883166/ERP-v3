import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import ProjectsPage from "../contracting/Projects";
import AppointmentsPage from "../medical/Appointments";
import EmployeesPage from "../hr/Employees";

const mocks = vi.hoisted(() => ({ codes: [] as string[], update: vi.fn(), create: vi.fn(), employeeGet: vi.fn(), employeeUpdate: vi.fn(), employeeCreate: vi.fn() }));
vi.mock("../../permissions", () => ({ usePermissions: () => ({ loading: false, hasPerm: (code: string) => mocks.codes.includes(code) }) }));
vi.mock("../../auth", () => ({ useAuth: () => ({ user: { company: 7 } }) }));
vi.mock("../../api", async (original) => {
  const api = await original<typeof import("../../api")>();
  return {
    ...api,
    apiGet: vi.fn().mockResolvedValue([]),
    hrApi: {
      ...api.hrApi,
      employees: { list: vi.fn().mockResolvedValue([]), get: mocks.employeeGet, update: mocks.employeeUpdate, create: mocks.employeeCreate },
      departments: { list: vi.fn().mockResolvedValue([]) },
      jobPositions: { list: vi.fn().mockResolvedValue([]) },
      payrollComponents: { list: vi.fn().mockResolvedValue([]) },
    },
    contractingApi: {
      ...api.contractingApi,
      projects: {
        list: vi.fn().mockResolvedValue([{ id: 3, name: "مشروع تجريبي", budget: 0, status: "PLANNING" }]),
        update: mocks.update,
        create: mocks.create,
      },
    },
  };
});

describe("edit and create forms use different grants", () => {
  it("does not show a new-appointment form to a medical editor without create permission", async () => {
    mocks.codes = ["medical:view", "medical:edit"];
    render(<MemoryRouter initialEntries={["/medical/appointments/new"]}><AppointmentsPage /></MemoryRouter>);
    await screen.findByRole("heading", { name: "حجز موعد" });
    expect(screen.queryByRole("button", { name: /^حفظ/ })).not.toBeInTheDocument();
  });

  it("does not show a new-project form to a project editor", async () => {
    mocks.codes = ["contracting:view", "contracting:edit"];
    render(<MemoryRouter initialEntries={["/contracting/projects/new"]}><ProjectsPage /></MemoryRouter>);
    await screen.findByRole("heading", { name: "مشروع جديد" });
    expect(screen.queryByLabelText("اسم المشروع *")).not.toBeInTheDocument();
  });

  it("lets the same project editor update a record without create permission", async () => {
    mocks.codes = ["contracting:view", "contracting:edit"];
    mocks.update.mockResolvedValue({ id: 3 });
    render(<MemoryRouter initialEntries={["/contracting/projects"]}><ProjectsPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "تعديل" }));
    fireEvent.change(screen.getByLabelText("اسم المشروع *"), { target: { value: "اسم معدل" } });
    fireEvent.submit(screen.getByLabelText("اسم المشروع *").closest("form")!);
    await waitFor(() => expect(mocks.update).toHaveBeenCalledWith(3, expect.objectContaining({ name: "اسم معدل" })));
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it("loads an employee by the edit URL and never falls back to creating a new employee", async () => {
    mocks.codes = ["hr:view", "hr:edit"];
    mocks.employeeGet.mockResolvedValue({
      id: 9, code: "E9", full_name_ar: "موظف تجريبي", branch: 1, currency: 1, status: "active",
      hire_date: "2026-12-01", basic_salary: "1000",
    });
    mocks.employeeUpdate.mockResolvedValue({ id: 9 });
    render(<MemoryRouter initialEntries={["/hr/employees/9/edit"]}><EmployeesPage /></MemoryRouter>);
    const field = await screen.findByLabelText("الاسم بالعربية *");
    expect(field).toHaveValue("موظف تجريبي");
    fireEvent.change(field, { target: { value: "اسم موظف معدل" } });
    fireEvent.submit(field.closest("form")!);
    await waitFor(() => expect(mocks.employeeUpdate).toHaveBeenCalledWith(9, expect.objectContaining({ full_name_ar: "اسم موظف معدل" })));
    expect(mocks.employeeGet).toHaveBeenCalledWith(9);
    expect(mocks.employeeCreate).not.toHaveBeenCalled();
  });
});
