// بند ٢٤٩: قيد افتتاحي — تغيير النطاق كان يُبقي المبالغ، فتُرحَّل أرصدة
// كُتبت لفرع على نطاق آخر بلا تحذير.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, branch: null },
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

import { apiGet } from "../../api";
import { OpeningEntryPage } from "../accounting/OpeningEntry";

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/core/branches/")) {
      return Promise.resolve([
        { id: 1, name: "الفرع الأول" },
        { id: 2, name: "الفرع الثاني" },
      ] as never);
    }
    if (path.startsWith("/accounting/opening-entry/")) {
      return Promise.resolve({ posted: false, excluded_codes: [] } as never);
    }
    if (path.startsWith("/accounting/accounts/")) {
      return Promise.resolve([
        { id: 7, code: "1300", name_ar: "مخزون", kind: "asset", parent: null, is_active: true },
      ] as never);
    }
    return Promise.resolve([] as never);
  });
});

describe("القيد الافتتاحي — نطاق القيد", () => {
  it("تغيير النطاق يمسح المبالغ بعد تأكيد صريح", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(
      <MemoryRouter>
        <OpeningEntryPage />
      </MemoryRouter>,
    );
    const row = (await screen.findByText(/1300 — مخزون/)).closest("tr")!;
    const debit = row.querySelectorAll("input")[0] as HTMLInputElement;
    fireEvent.change(debit, { target: { value: "500" } });
    expect((row.querySelectorAll("input")[0] as HTMLInputElement).value).toBe("500");

    const scopeSelect = (await screen.findByText("الفرع الأول")).closest("select")!;
    fireEvent.change(scopeSelect, { target: { value: "2" } });

    expect(confirmSpy).toHaveBeenCalled();
    await waitFor(() => {
      const fresh = screen.getByText(/1300 — مخزون/).closest("tr")!;
      expect((fresh.querySelectorAll("input")[0] as HTMLInputElement).value).toBe("");
    });
  });

  it("رفض التأكيد يُبقي النطاق والمبالغ كما هي", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(
      <MemoryRouter>
        <OpeningEntryPage />
      </MemoryRouter>,
    );
    const row = (await screen.findByText(/1300 — مخزون/)).closest("tr")!;
    fireEvent.change(row.querySelectorAll("input")[0] as HTMLInputElement, {
      target: { value: "300" },
    });
    const scopeSelect = (await screen.findByText("الفرع الأول")).closest("select")!;
    const before = (scopeSelect as HTMLSelectElement).value;
    fireEvent.change(scopeSelect, { target: { value: "2" } });

    expect((scopeSelect as HTMLSelectElement).value).toBe(before);
    expect((screen.getByText(/1300 — مخزون/).closest("tr")!.querySelectorAll("input")[0] as HTMLInputElement).value).toBe("300");
  });
});

describe("القيد الافتتاحي — السنة المالية المقفولة", () => {
  it("تعطّل الزر وتقول السبب قبل الإرسال", async () => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.startsWith("/core/branches/")) {
        return Promise.resolve([{ id: 1, name: "الفرع الأول" }] as never);
      }
      if (path.startsWith("/accounting/opening-entry/")) {
        return Promise.resolve({
          posted: false,
          excluded_codes: [],
          period_open: false,
          period_name: "2024",
        } as never);
      }
      if (path.startsWith("/accounting/accounts/")) {
        return Promise.resolve([
          { id: 7, code: "1300", name_ar: "مخزون", kind: "asset", parent: null, is_active: true },
        ] as never);
      }
      return Promise.resolve([] as never);
    });
    render(
      <MemoryRouter>
        <OpeningEntryPage />
      </MemoryRouter>,
    );
    const note = await screen.findByText(/السنة المالية مقفولة/);
    expect(note.textContent).toContain("2024");
    const submit = screen.getByRole("button", { name: /ترحيل القيد الافتتاحي/ }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    // التاريخ يُرسل مع الحالة حتى يعرف الخادم أي سنة نفحص.
    const urls = vi.mocked(apiGet).mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("/accounting/opening-entry/") && u.includes("date="))).toBe(true);
  });
});
