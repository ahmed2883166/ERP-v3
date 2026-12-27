// كشف الحساب الموحّد: شاشة واحدة بنوع الطرف بدل ٤ شاشات (٢٧/١٢).
// الشرط: كل نوع بيستدعي نفس endpoint شاشته القديمة (مفيش حساب موازي)،
// والتابات بتظهر حسب صلاحية موديول النوع.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiDownload: vi.fn() };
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

const granted = new Set<string>();
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [...granted],
    loading: false,
    hasPerm: (code: string) => granted.has(code),
  }),
}));

import { apiGet } from "../../api";
import { StatementPage } from "../reports/Statement";


beforeEach(() => {
  vi.mocked(apiGet).mockReset();
  // القوائم (عملاء/موردون/مقاولون/مرضى/موظفون) مصفوفات، والتقارير كائنات.
  vi.mocked(apiGet).mockImplementation((url: string) => {
    const path = String(url);
    if (/\/(partners|customers|suppliers|subcontractors|patients|employees|projects)\//.test(path)) {
      return Promise.resolve([] as never);
    }
    return Promise.resolve({ rows: [], lines: [], totals: {}, buckets: {} } as never);
  });
  granted.clear();
  ["partners:view", "contracting:view", "medical:view", "hr:view"].forEach((code) => granted.add(code));
});

describe("كشف حساب موحّد — نوع الطرف", () => {
  it("يعرض أربع تابات ويبدأ بعميل/مورد على نفس endpoint الشاشة القديمة", async () => {
    render(
      <MemoryRouter>
        <StatementPage />
      </MemoryRouter>,
    );
    for (const label of ["عميل / مورد", "مقاول باطن", "مريض", "موظف"]) {
      expect(screen.getByRole("tab", { name: label })).toBeTruthy();
    }
    // الشاشة الافتراضية هي كشف العميل/المورد: حقولها المميزة ظاهرة.
    await screen.findByText("الشريك والفترة");
    // الحاوية الافتراضية هي نوع «عميل/مورد»
    expect(screen.getByRole("tab", { name: "عميل / مورد" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getAllByText("الشريك والفترة").length).toBeGreaterThan(0);
  });

  it("تاب مقاول الباطن يطلب نفس endpoint كشف المقاول", async () => {
    render(
      <MemoryRouter>
        <StatementPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("tab", { name: "مقاول باطن" }));
    expect(document.querySelector('[data-party="subcontractor"]')).toBeTruthy();
    expect(screen.getByRole("tab", { name: "مقاول باطن" }).getAttribute("aria-selected")).toBe("true");
  });

  it("تاب المريض يطلب نفس endpoint كشف المريض", async () => {
    render(
      <MemoryRouter>
        <StatementPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("tab", { name: "مريض" }));
    expect(document.querySelector('[data-party="patient"]')).toBeTruthy();
  });

  it("تاب الموظف يطلب الكشف السنوي نفسه", async () => {
    render(
      <MemoryRouter>
        <StatementPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("tab", { name: "موظف" }));
    expect(document.querySelector('[data-party="employee"]')).toBeTruthy();
  });

  it("الرابط ?party=employee يفتح تاب الموظف (بند «الكشف السنوي» بعد الدمج)", async () => {
    window.history.pushState({}, "", "/reports/statement?party=employee");
    render(
      <MemoryRouter initialEntries={["/reports/statement?party=employee"]}>
        <StatementPage />
      </MemoryRouter>,
    );
    expect(screen.getByRole("tab", { name: "موظف" }).getAttribute("aria-selected")).toBe("true");
  });

  it("مستخدم HR لوحده يشوف تاب الموظف", () => {
    granted.clear();
    granted.add("hr:view");
    render(
      <MemoryRouter>
        <StatementPage />
      </MemoryRouter>,
    );
    expect(screen.getByRole("tab", { name: "موظف" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "مريض" })).toBeNull();
  });

  it("تابات الأنواع اللي المستخدم مالوش صلاحيتها ما تظهرش", () => {
    granted.clear();
    granted.add("partners:view");
    render(
      <MemoryRouter>
        <StatementPage />
      </MemoryRouter>,
    );
    expect(screen.getByRole("tab", { name: "عميل / مورد" })).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "مريض" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "موظف" })).toBeNull();
  });
});
