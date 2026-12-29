// إيصال العميل: مفتاح عدم تكرار — دبل-كليك أو retry شبكة لا ينشئ إيصالين
// (وسلفتين وحركتي خزينة). المفتاح يُولَّد مع النموذج، يثبت على الخطأ،
// ويتبدّل بعد نجاح الحفظ فقط.
//
// الحقول تُحدَّد بترتيبها في الـform (selects) مش بالنص العربي: النص بيتغيّر،
// والترتيب مثبت في JSX.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, branch: 1 },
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

import { apiGet, apiPost } from "../../api";
import CustomerReceiptsPage from "../CustomerReceipts";
import { pickSearchByLabel } from "../../test/pickers";

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/partners/customers/")) {
      return Promise.resolve([{ id: 5, name: "عميل الاختبار" }] as never);
    }
    if (path.startsWith("/core/branches/")) {
      return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
    }
    if (path.startsWith("/treasury/accounts/")) {
      return Promise.resolve([{ id: 3, name: "البنك", kind: "BANK" }] as never);
    }
    return Promise.resolve([] as never);
  });
});

const keyOf = (call: number) =>
  (vi.mocked(apiPost).mock.calls[call][1] as { idempotency_key?: string }).idempotency_key;

/** يملأ أول نموذج إيصال في الصفحة ويرسله. */
async function fillAndSubmit() {
  const form = (await screen.findByRole("button", { name: /حفظ|تسجيل|إنشاء/ })).closest("form")!;
  // العميل بقى منتقي بحث؛ الفرع والخزينة لسه <select>.
  pickSearchByLabel(/العميل/, "عميل الاختبار");
  fireEvent.change(screen.getByLabelText(/الفرع/), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText(/حساب الخزينة/), { target: { value: "3" } });
  const amount = form.querySelector('input[type="number"]') as HTMLInputElement;
  fireEvent.change(amount, { target: { value: "500" } });
  fireEvent.submit(form);
}

describe("إيصال العميل — مفتاح عدم التكرار", () => {
  it("يثبت على الخطأ ويتبدّل بعد النجاح فقط", async () => {
    vi.mocked(apiPost)
      .mockRejectedValueOnce(new Error("انقطاع الشبكة"))
      .mockResolvedValue({ id: 1 } as never);

    render(
      <MemoryRouter initialEntries={["/retail/receipts/new"]}>
        <CustomerReceiptsPage />
      </MemoryRouter>,
    );

    await fillAndSubmit();
    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(1));
    const first = keyOf(0);
    expect(first).toBeTruthy();

    // إعادة الإرسال بعد الخطأ: نفس المفتاح، وإلا صار إيصالًا ثانيًا.
    await fillAndSubmit();
    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(2));
    expect(keyOf(1)).toBe(first);

    // بعد النجاح الشاشة بترجع للقائمة؛ النموذج الجديد (تركيب جديد) بياخد
    // مفتاحًا جديدًا — أي إيصال تالٍ لا يحمل مفتاح إيصال محفوظ.
    await waitFor(() => expect(screen.queryByRole("button", { name: /حفظ|تسجيل|إنشاء/ })).toBeNull());
    vi.mocked(apiPost).mockResolvedValue({ id: 2 } as never);
    render(
      <MemoryRouter initialEntries={["/retail/receipts/new"]}>
        <CustomerReceiptsPage />
      </MemoryRouter>,
    );
    await fillAndSubmit();
    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(3));
    expect(keyOf(2)).toBeTruthy();
    expect(keyOf(2)).not.toBe(first);
  });
});
