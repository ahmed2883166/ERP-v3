// شاشة الأطراف الموحّدة (٢٧/١٢): نوع الطرف هو اللي بيحدد الحقول المعروضة،
// والتابات بتظهر حسب صلاحية موديول النوع بس.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn() };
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
import PartiesPage from "../Parties";

const CUSTOMER = {
  id: 1,
  name: "شركة النور للتجارة",
  phone: "01000000001",
  email: "nour@example.com",
  tax_number: "100-200",
  credit_limit: 50000,
  outstanding: 12000,
  credit_status: "ok",
  payment_terms_days: 30,
  payment_term: 1,
  discount_percent: 2,
  discount_fixed: 0,
  opening_balance: 0,
};

const SUPPLIER = { id: 2, name: "مورد الدلتا", phone: "01000000002", outstanding: 3000, payment_term: 1 };

const SUBCONTRACTOR = {
  id: 3,
  name: "مقاول النيل",
  specialty: "نجارة",
  phone: "01000000003",
  tax_number: "300-400",
  is_active: true,
};

const PATIENT = {
  id: 4,
  name: "مريض أحمد",
  phone: "01000000004",
  age: 40,
  gender: "MALE",
  blood_type: "O+",
  chronic_conditions: "سكر",
  allergies: "بنسلين",
  insurance_company: "مصر للتأمين",
  insurance_policy_number: "POL-9",
  insurance_coverage_pct: 80,
};

const OWNER = {
  id: 5,
  owner: 9,
  owner_name: "صاحب العربية محمد",
  owner_phone: "01000000005",
  country_display: "مصر",
  vehicles_count: 2,
  notes: "ملاحظة",
};

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiGet).mockImplementation((url: string) => {
    const path = String(url);
    if (path.startsWith("/partners/customers/")) return Promise.resolve([CUSTOMER] as never);
    if (path.startsWith("/partners/suppliers/")) return Promise.resolve([SUPPLIER] as never);
    if (path.startsWith("/partners/payment-terms/")) return Promise.resolve([{ id: 1, name: "آجل 30 يوم" }] as never);
    if (path.startsWith("/contracting/subcontractors/")) return Promise.resolve([SUBCONTRACTOR] as never);
    if (path.startsWith("/medical/patients/")) return Promise.resolve([PATIENT] as never);
    if (path.startsWith("/logistics/owner-profiles/")) return Promise.resolve([OWNER] as never);
    return Promise.resolve([] as never);
  });
  granted.clear();
  ["partners:view", "contracting:view", "medical:view", "logistics:view"].forEach((code) => granted.add(code));
});

describe("شاشة الأطراف — نوع الطرف بيحدد الحقول", () => {
  it("تعرض تاب لكل نوع أطراف عنده صلاحية", () => {
    render(
      <MemoryRouter>
        <PartiesPage />
      </MemoryRouter>,
    );
    for (const label of ["عملاء", "موردون", "مقاولو باطن", "مرضى", "أصحاب عربيات"]) {
      expect(screen.getByRole("tab", { name: label })).toBeTruthy();
    }
  });

  it("بصلاحية طبية بس: تاب المرضى لوحده ومفيش طلب على العملاء", async () => {
    granted.clear();
    granted.add("medical:view");
    render(
      <MemoryRouter>
        <PartiesPage />
      </MemoryRouter>,
    );
    expect(screen.queryByRole("tab", { name: "عملاء" })).toBeNull();
    expect(screen.getByRole("tab", { name: "مرضى" })).toBeTruthy();
    await screen.findByText("مريض أحمد");
    const urls = vi.mocked(apiGet).mock.calls.map((call) => String(call[0]));
    expect(urls.some((url) => url.startsWith("/partners/customers/"))).toBe(false);
  });

  it("بطاقة العميل: حد الائتمان والمهلة والرصيد — ومفيش حقول مريض", async () => {
    render(
      <MemoryRouter>
        <PartiesPage />
      </MemoryRouter>,
    );
    await screen.findByText("شركة النور للتجارة");
    fireEvent.click(screen.getByRole("button", { name: "البطاقة" }));
    await screen.findByText("بطاقة الطرف — شركة النور للتجارة");
    expect(screen.getAllByText("حد الائتمان").length).toBeGreaterThan(0);
    expect(screen.getAllByText("مهلة السماح").length).toBeGreaterThan(0);
    expect(screen.getAllByText("الرصيد الحالي").length).toBeGreaterThan(0);
    expect(screen.queryByText("أمراض مزمنة")).toBeNull();
  });

  it("بطاقة المريض: الملف والتأمين — ومفيش حد ائتمان", async () => {
    render(
      <MemoryRouter>
        <PartiesPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("tab", { name: "مرضى" }));
    await screen.findByText("مريض أحمد");
    fireEvent.click(screen.getByRole("button", { name: "البطاقة" }));
    await screen.findByText("بطاقة الطرف — مريض أحمد");
    expect(screen.getAllByText("أمراض مزمنة").length).toBeGreaterThan(0);
    expect(screen.getAllByText("شركة التأمين").length).toBeGreaterThan(0);
    expect(screen.queryByText("حد الائتمان")).toBeNull();
  });

  it("صاحب العربية: البلد وعدد العربيات في القائمة", async () => {
    render(
      <MemoryRouter>
        <PartiesPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("tab", { name: "أصحاب عربيات" }));
    await screen.findByText("صاحب العربية محمد");
    expect(screen.getByText("مصر")).toBeTruthy();
    expect(screen.getByText("2")).toBeTruthy();
  });

  it("مقاول الباطن: التخصص والمحتجز في بطاقته", async () => {
    render(
      <MemoryRouter>
        <PartiesPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("tab", { name: "مقاولو باطن" }));
    await screen.findByText("مقاول النيل");
    fireEvent.click(screen.getByRole("button", { name: "البطاقة" }));
    await screen.findByText("بطاقة الطرف — مقاول النيل");
    expect(screen.getAllByText("التخصص").length).toBeGreaterThan(0);
    expect(screen.getByText("المحتجز والمستخلصات")).toBeTruthy();
  });
});
