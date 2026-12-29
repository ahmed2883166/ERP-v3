// شاشة الخزينة — إنشاء حساب جديد: الزر كان يفشل دايمًا 400 لأن الواجهة
// كانت ترسل company (حقل للقراءة فقط) ولا ترسل حساب الدليل (مطلوب).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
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
  }),
}));

import { apiGet, apiPost } from "../../api";
import TreasuryPage from "../Treasury";
import { pickSearchOption } from "../../test/pickers";

describe("TreasuryPage — إنشاء حساب خزينة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/accounting/accounts/")) {
        // حساب الخزينة يقرأ قائمة treasury=1، والحساب المقابل يقرأ
        // القائمة الكاملة — كلاهما من نفس المسار بفلتر مختلف.
        return Promise.resolve([
          { id: 11, code: "1000", name_ar: "الصندوق", kind: "asset" },
          { id: 12, code: "1010", name_ar: "البنك الأهلي", kind: "asset" },
          { id: 13, code: "1010-1", name_ar: "بنك مشغول", kind: "asset" },
          { id: 21, code: "3100", name_ar: "رأس المال", kind: "equity" },
        ]);
      }
      if (path.includes("/treasury/accounts/reconciliation/")) return Promise.resolve([]);
      if (path.includes("/treasury/accounts/"))
        return Promise.resolve([
          {
            id: 5,
            name: "خزينة موجودة",
            kind: "BANK",
            current_balance: 1000,
            account: 13,
          },
        ]);
      if (path.includes("/currency/list/"))
        return Promise.resolve({
          base_currency: { id: 1, code: "EGP", name_ar: "جنيه مصري" },
          currencies: [],
        });
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockResolvedValue({ id: 9 });
  });

  it("يقرأ قائمة حسابات الخزينة بفلتر treasury=1", async () => {
    render(
      <MemoryRouter initialEntries={["/treasury/accounts/new"]}>
        <TreasuryPage />
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(vi.mocked(apiGet)).toHaveBeenCalledWith(expect.stringContaining("treasury=1")),
    );
  });

  it("يرسل الاسم وحساب الدليل والرصيد الافتتاحي بلا company ويحفظ بنجاح", async () => {
    render(
      <MemoryRouter initialEntries={["/treasury/accounts/new"]}>
        <TreasuryPage />
      </MemoryRouter>,
    );

    const name = await screen.findByLabelText("اسم الحساب *");
    // حساب الدليل بقى منتقي بحث: القايمة بتظهر عند فتح الخانة.
    const accountInput = await screen.findByLabelText("حساب الدليل");
    fireEvent.focus(accountInput);
    await waitFor(() =>
      expect(screen.getByText("1010 — البنك الأهلي")).toBeTruthy(),
    );

    // حساب الدليل المرتبط بخزينة موجودة لا يُعرض أصلًا (السيرفر يرفضه).
    expect(screen.queryByText("1010-1 — بنك مشغول")).toBeNull();
    // حساب غير أصول لا يُعرض.
    expect(screen.queryByText("3100 — رأس المال")).toBeNull();

    fireEvent.change(name, { target: { value: "خزينة فرع طنطا" } });
    pickSearchOption(accountInput, "1010 — البنك الأهلي");
    fireEvent.change(screen.getByLabelText("الرصيد الافتتاحي"), {
      target: { value: "5000" },
    });
    fireEvent.click(screen.getByRole("button", { name: "إضافة حساب" }));

    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(1));
    const [path, payload] = vi.mocked(apiPost).mock.calls[0];
    expect(path).toBe("/treasury/accounts/");
    expect(payload).toEqual({
      name: "خزينة فرع طنطا",
      kind: "CASH",
      account: 12,
      currency: null,
      opening_balance: 5000,
      // تاريخ الرصيد الافتتاحي: فارغ ⇒ الخادم يستخدم بداية أقدم سنة مالية.
      opening_date: null,
      opening_amount_fc: null,
      opening_rate: null,
    });
    expect(payload).not.toHaveProperty("company");
    // بعد الحفظ تُحدَّث القائمة والمطابقة.
    await waitFor(() =>
      expect(vi.mocked(apiGet).mock.calls.some(([p]) => p.includes("/treasury/accounts/reconciliation/"))).toBe(true),
    );
    // والعنوان بيوعد بالرجوع للقائمة — نرجع فعلًا: جدول الحسابات يظهر
    // بدل النموذج.
    expect(await screen.findByText("خزينة موجودة")).toBeTruthy();
    expect(screen.queryByLabelText("اسم الحساب *")).toBeNull();
    expect(screen.queryByText(/تعذّر حفظ الحساب/)).toBeNull();
  });

  it("لا يرسل الطلب بلا حساب دليل ويعرض رسالة عربية", async () => {
    render(
      <MemoryRouter initialEntries={["/treasury/accounts/new"]}>
        <TreasuryPage />
      </MemoryRouter>,
    );

    const name = await screen.findByLabelText("اسم الحساب *");
    fireEvent.change(name, { target: { value: "خزينة بلا ربط" } });
    fireEvent.click(screen.getByRole("button", { name: "إضافة حساب" }));

    expect(await screen.findByText("اختر حساب الدليل المرتبط بالخزينة.")).toBeTruthy();
    expect(vi.mocked(apiPost)).not.toHaveBeenCalled();
  });
  it("الانتقال من قائمة الحسابات إلى نموذج الإنشاء لا يكسر ترتيب الـhooks", async () => {
    render(
      <MemoryRouter initialEntries={["/treasury"]}>
        <TreasuryPage />
      </MemoryRouter>,
    );

    const link = await screen.findByText("+ حساب جديد");
    fireEvent.click(link);

    // الشاشة تتبدّل لنموذج الإنشاء بدل ما الصفحة تسقط بخطأ hooks.
    expect(await screen.findByLabelText("اسم الحساب *")).toBeTruthy();
    expect(screen.getByText("بيانات الحساب")).toBeTruthy();
  });
});
