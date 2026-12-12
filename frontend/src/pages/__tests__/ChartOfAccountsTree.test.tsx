// دليل الحسابات شجرة: العرض الهرمي، البحث الذي يفتح الفروع، وإضافة فرعي من الشاشة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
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

import { apiGet, apiPost } from "../../api";
import ChartOfAccountsPage from "../ChartOfAccounts";

const accounts = [
  { id: 1, company: 1, code: "1000", name_ar: "النقدية بالصندوق", kind: "asset", parent: null, is_active: true },
  { id: 2, company: 1, code: "1001", name_ar: "صندوق الكاشير", kind: "asset", parent: 1, is_active: true },
  { id: 3, company: 1, code: "1002", name_ar: "صندوق المصروفات", kind: "asset", parent: 1, is_active: true },
  { id: 4, company: 1, code: "4000", name_ar: "إيرادات المبيعات", kind: "revenue", parent: null, is_active: true },
  { id: 5, company: 1, code: "4001", name_ar: "مبيعات الجملة", kind: "revenue", parent: 4, is_active: true },
  { id: 6, company: 1, code: "40011", name_ar: "مبيعات جملة غذائية", kind: "revenue", parent: 5, is_active: true },
];

/** صف الحساب في الجدول: أول خلية تحمل الاسم هي خلية الشجرة. */
function rowOf(name: string): HTMLElement {
  const cell = screen.getAllByText(name)[0];
  const row = cell.closest("tr");
  if (!row) throw new Error(`لا صف للحساب ${name}`);
  return row as HTMLElement;
}

describe("دليل الحسابات — الشجرة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/accounting/account-settings/")) {
        return Promise.resolve({ id: 1, unbilled_revenue_account: null } as never);
      }
      return Promise.resolve(accounts as never);
    });
    vi.mocked(apiPost).mockResolvedValue({ id: 7 } as never);
  });

  it("يعرض المستويات الثلاثة، ويطوي فرع الأب عند الضغط", async () => {
    render(<ChartOfAccountsPage />);
    await screen.findAllByText("النقدية بالصندوق");
    expect(screen.getByText("صندوق الكاشير")).toBeTruthy();
    expect(screen.getByText("مبيعات جملة غذائية")).toBeTruthy();

    const parentRow = rowOf("إيرادات المبيعات");
    fireEvent.click(within(parentRow).getByRole("button", { name: "طي الفروع" }));

    expect(screen.queryByText("مبيعات الجملة")).toBeNull();
    expect(screen.queryByText("مبيعات جملة غذائية")).toBeNull();
    // الفرع الآخر لم يُمسّ
    expect(screen.getByText("صندوق الكاشير")).toBeTruthy();
  });

  it("يعرض المسار الكامل للحساب", async () => {
    render(<ChartOfAccountsPage />);
    await screen.findAllByText("مبيعات جملة غذائية");
    expect(screen.getByText("إيرادات المبيعات > مبيعات الجملة > مبيعات جملة غذائية")).toBeTruthy();
  });

  it("البحث يُظهر الحساب وأسلافه ويفتح الفروع حتى لو كانت مطوية", async () => {
    render(<ChartOfAccountsPage />);
    await screen.findAllByText("مبيعات جملة غذائية");

    fireEvent.click(screen.getByRole("button", { name: "طي الكل" }));
    expect(screen.queryByText("مبيعات جملة غذائية")).toBeNull();

    fireEvent.change(screen.getByLabelText("بحث بالكود أو الاسم"), { target: { value: "غذائية" } });

    expect(screen.getAllByText("مبيعات جملة غذائية").length).toBeGreaterThan(0);
    expect(screen.getAllByText("مبيعات الجملة").length).toBeGreaterThan(0);
    expect(screen.getAllByText("إيرادات المبيعات").length).toBeGreaterThan(0);
    expect(screen.queryByText("صندوق الكاشير")).toBeNull();
  });

  it("فلتر النوع يبقي الأب في الشجرة", async () => {
    render(<ChartOfAccountsPage />);
    await screen.findAllByText("مبيعات جملة غذائية");
    fireEvent.change(screen.getByLabelText("النوع"), { target: { value: "revenue" } });
    expect(screen.getAllByText("إيرادات المبيعات").length).toBeGreaterThan(0);
    expect(screen.queryByText("صندوق الكاشير")).toBeNull();
  });

  it("إضافة حساب فرعي ترسل الأب المختار من القائمة لا مكتوبًا", async () => {
    render(<ChartOfAccountsPage />);
    await screen.findAllByText("صندوق الكاشير");

    fireEvent.click(within(rowOf("النقدية بالصندوق")).getByRole("button", { name: "+ فرعي" }));

    const parentSelect = screen.getByLabelText("الحساب الأب") as HTMLSelectElement;
    expect(parentSelect.value).toBe("1");
    // النوع يأتي من الأب
    expect((screen.getByLabelText("نوع الحساب") as HTMLInputElement).value).toBe("أصول");

    fireEvent.change(screen.getByLabelText("الكود *"), { target: { value: "1003" } });
    fireEvent.change(screen.getByLabelText("الاسم بالعربية *"), { target: { value: "صندوق الفرع" } });
    fireEvent.click(screen.getByRole("button", { name: "إضافة الحساب" }));

    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalled());
    const [path, body] = vi.mocked(apiPost).mock.calls[0];
    expect(String(path)).toContain("/accounting/accounts/");
    expect(body).toMatchObject({ code: "1003", name_ar: "صندوق الفرع", kind: "asset", parent: 1 });
  });

  it("قائمة الأب عند التعديل تستثني الحساب وأبناءه وأحفاده", async () => {
    render(<ChartOfAccountsPage />);
    await screen.findAllByText("إيرادات المبيعات");

    fireEvent.click(within(rowOf("إيرادات المبيعات")).getByRole("button", { name: "تعديل" }));
    const parentSelect = screen.getByLabelText("الحساب الأب") as HTMLSelectElement;
    const values = Array.from(parentSelect.options).map((o) => o.value);
    expect(values).toContain("1");
    expect(values).not.toContain("4");
    expect(values).not.toContain("5");
    expect(values).not.toContain("6");
  });
});
