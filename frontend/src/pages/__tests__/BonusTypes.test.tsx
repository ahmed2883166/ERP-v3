// أنواع المكافآت: القائمة تعرض نوع المكافأة بأعمدتها، وفورم «نوع جديد»
// يفتح خاضعًا للضريبة افتراضيًا (قرار: الافتراضي هو الأمان) ويُرسل
// affects_taxable_base=true مع kind=earning. ومنتقي حساب المصروف مغلق
// (لا يعرض الشجرة) حتى يطلبه المستخدم — ملاحظة أحمد على الشاشة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    hrApi: {
      ...original.hrApi,
      payrollComponents: {
        ...original.hrApi.payrollComponents,
        list: vi.fn(),
        create: vi.fn(),
      },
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
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
    hasCompanyPerm: () => true,
  }),
}));

import { apiGet, hrApi } from "../../api";
import BonusTypesPage from "../hr/BonusTypes";

const bonusTypes = [
  {
    id: 11,
    code: "BONUS-PERF",
    name_ar: "مكافأة أداء",
    kind: "earning",
    method: "percent_basic",
    base: "basic",
    default_value: 0,
    affects_taxable_base: true,
    affects_insurance_base: false,
    is_active: true,
  },
  {
    id: 12,
    code: "BONUS-EID",
    name_ar: "مكافأة عيد",
    kind: "earning",
    method: "fixed",
    base: "basic",
    default_value: 1000,
    affects_taxable_base: false,
    affects_insurance_base: false,
    is_active: true,
  },
  {
    id: 13,
    code: "TAX",
    name_ar: "ضريبة كسب العمل",
    kind: "deduction",
    method: "progressive_tax",
    default_value: 0,
    affects_taxable_base: false,
    is_active: true,
  },
];

const accounts = [{ id: 77, code: "6200", name: "مصروفات المرتبات والأجور", kind: "expense" }];

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <BonusTypesPage />
    </MemoryRouter>,
  );
}

describe("BonusTypesPage — أنواع المكافآت", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockResolvedValue(accounts as never);
    vi.mocked(hrApi.payrollComponents.list).mockResolvedValue(bonusTypes as never);
    vi.mocked(hrApi.payrollComponents.create).mockReset();
  });

  it("يعرض أنواع المكافآت فقط، لا البنود القانونية", async () => {
    renderAt("/hr/bonus-types");
    expect(await screen.findByText("مكافأة أداء")).toBeInTheDocument();
    expect(screen.getByText("مكافأة عيد")).toBeInTheDocument();
    expect(screen.queryByText("ضريبة كسب العمل")).not.toBeInTheDocument();
    expect(screen.getByText("خاضع للضريبة")).toBeInTheDocument();
    expect(screen.getByText("معفى")).toBeInTheDocument();
  });

  it("يحفظ نوعًا جديدًا خاضعًا للضريبة افتراضيًا", async () => {
    vi.mocked(hrApi.payrollComponents.create).mockResolvedValue({ id: 20 } as never);
    renderAt("/hr/bonus-types/new");

    const taxable = await screen.findByRole("checkbox");
    expect(taxable).toBeChecked();

    fireEvent.change(screen.getByLabelText("اسم المكافأة *"), {
      target: { value: "مكافأة مشروع" },
    });
    fireEvent.change(screen.getByLabelText("الكود *"), { target: { value: "BONUS-PRJ" } });
    await waitFor(() => expect(apiGet).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "حفظ النوع" }));

    await waitFor(() => expect(hrApi.payrollComponents.create).toHaveBeenCalled());
    const [body] = vi.mocked(hrApi.payrollComponents.create).mock.calls[0] as [Record<string, unknown>];
    expect(body.kind).toBe("earning");
    expect(body.affects_taxable_base).toBe(true);
    expect(body.affects_insurance_base).toBe(false);
    expect(body.code).toBe("BONUS-PRJ");
    expect(body.expense_account).toBe(77);
  });

  it("منتقي حساب المصروف مغلق حتى يطلبه المستخدم", async () => {
    renderAt("/hr/bonus-types/new");
    // الحساب الافتراضي 6200 مختار: يُعرض الحساب وحده بلا شجرة حسابات.
    const clear = await screen.findByRole("button", { name: /مسح حساب المصروف/ });
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    fireEvent.click(clear);
    expect(await screen.findByRole("listbox")).toBeInTheDocument();
  });
});
