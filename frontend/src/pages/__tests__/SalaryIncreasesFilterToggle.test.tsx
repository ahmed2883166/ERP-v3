// قاعدة ٢ يناير (تصحيح الأب ٢:٢٨ م): شاشة العلاوة = /hr/salary-increases.
// البيانات الأساسية ظاهرة دايمًا، والفلاتر (الإدارة · الدرجة · المسمى ·
// الفرع) مخفية لحد ما تدوس «فلتر». زرار «كل الموظفين» جنبه يمسح الفلترة
// كلها فترجع القايمة كاملة. الفلترة هي اللي تحدد مين يستحق، واللي مش مطابق
// بيروح تاب «غير مستحقين».
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(() => Promise.resolve([])),
    apiPost: vi.fn(() => Promise.resolve({})),
    apiPatch: vi.fn(() => Promise.resolve({})),
    apiDelete: vi.fn(() => Promise.resolve({})),
    apiDownload: vi.fn(() => Promise.resolve()),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", first_name: "مدير", role: "admin", company: 1, is_superuser: true },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  hasAnyPerm: (p: (code: string) => boolean, codes: string[]) => codes.some((c) => p(c)),
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import SalaryIncreasesPage from "../hr/SalaryIncreases";

const renderNew = () =>
  render(
    <MemoryRouter initialEntries={["/hr/salary-increases/new"]}>
      <SalaryIncreasesPage />
    </MemoryRouter>,
  );

beforeEach(() => {
  vi.clearAllMocks();
});

describe("شاشة العلاوة — زرار «كل الموظفين» وزرار «فلتر»", () => {
  it("الحقول الأساسية ظاهرة والفلاتر مش موجودة قبل الدوس", () => {
    renderNew();
    // أساسي
    expect(screen.getByText("العنوان *")).toBeTruthy();
    expect(screen.getByText("القيمة *")).toBeTruthy();
    expect(screen.getByText("طريقة التطبيق *")).toBeTruthy();
    expect(screen.getByText("شهر السريان *")).toBeTruthy();
    // الزرارين موجودين، والفلاتر مخفية
    expect(screen.getByRole("button", { name: /كل الموظفين/ })).toBeTruthy();
    const toggle = screen.getByRole("button", { name: /^فلتر$/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("الإدارة (فلتر)")).toBeNull();
    expect(screen.queryByText("الدرجة الوظيفية")).toBeNull();
    expect(screen.queryByText("المسمى الوظيفي")).toBeNull();
    expect(screen.queryByText("الفرع (فلتر)")).toBeNull();
  });

  it("الزرار يفتح الفلاتر ويقفلها، والأساسي ما بيتأثرش", () => {
    renderNew();
    fireEvent.click(screen.getByRole("button", { name: /^فلتر$/ }));
    expect(screen.getByText("الإدارة (فلتر)")).toBeTruthy();
    expect(screen.getByText("الدرجة الوظيفية")).toBeTruthy();
    expect(screen.getByText("المسمى الوظيفي")).toBeTruthy();
    expect(screen.getByText("الفرع (فلتر)")).toBeTruthy();

    // «كل الموظفين» متاح والفلتر مفتوح كمان.
    expect(screen.getByRole("button", { name: /كل الموظفين/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /إخفاء فلتر/ }));
    expect(screen.queryByText("الإدارة (فلتر)")).toBeNull();
    expect(screen.getByText("القيمة *")).toBeTruthy();
  });
});
