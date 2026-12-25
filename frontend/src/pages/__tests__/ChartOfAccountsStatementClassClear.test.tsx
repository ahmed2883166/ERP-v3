// بند ٢٥٨: «تصنيف تلقائي» في دليل الحسابات كان يحذف statement_class من جسم
// PATCH فيبقي الخادم التصنيف القديم؛ الصحيح إرساله null ليمسحه.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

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

import { apiGet, apiPatch } from "../../api";
import ChartOfAccountsPage from "../ChartOfAccounts";

const accounts = [
  {
    id: 1,
    company: 1,
    code: "1200",
    name_ar: "أثاث ومفروشات",
    kind: "asset",
    parent: null,
    is_active: true,
    statement_class: "NON_CURRENT_ASSET",
    statement_class_estimated: false,
  },
];

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/accounting/account-settings/")) {
      return Promise.resolve({ id: 1, unbilled_revenue_account: null } as never);
    }
    return Promise.resolve(accounts as never);
  });
  vi.mocked(apiPatch).mockResolvedValue({ id: 1 } as never);
});

describe("دليل الحسابات — تصنيف القوائم", () => {
  it("يرسل statement_class فارغًا (null) عند اختيار «تصنيف تلقائي»", async () => {
    render(<ChartOfAccountsPage />);
    const editButton = await screen.findByRole("button", { name: "تعديل" });
    fireEvent.click(editButton);

    const statementSelect = (await screen.findByLabelText(
      "التصنيف في القوائم",
    )) as HTMLSelectElement;
    expect(statementSelect.value).toBe("NON_CURRENT_ASSET");

    fireEvent.change(statementSelect, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));

    expect(vi.mocked(apiPatch)).toHaveBeenCalledTimes(1);
    const body = vi.mocked(apiPatch).mock.calls[0][1] as Record<string, unknown>;
    // الحقل موجود بقيمة null — لا محذوفًا من الجسم.
    expect("statement_class" in body).toBe(true);
    expect(body.statement_class).toBeNull();
  });
});
