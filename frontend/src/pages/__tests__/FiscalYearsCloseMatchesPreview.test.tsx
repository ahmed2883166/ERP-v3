// بند ٢٥١: معاينة سنة وزرار يقفل سنة أخرى — رد معاينة متأخر كان يطمس
// معاينة السنة المختارة، والإقفال كان يُرسل السنة المختارة بمعاينة غيرها.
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

import { apiGet, apiPost } from "../../api";
import FiscalYearsPage from "../FiscalYears";

const years = [
  { id: 1, name: "2025", start_date: "2025-01-01", end_date: "2025-12-31", status: "OPEN" },
  { id: 2, name: "2026", start_date: "2026-01-01", end_date: "2026-12-31", status: "OPEN" },
];

const previewOf = (label: string) => ({
  can_close: true,
  blockers: [],
  notices: [],
  rows: [],
  net_profit: "0",
  year: label,
});

let resolveYear1: (value: unknown) => void = () => {};

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/preview_close/")) {
      if (path.includes("/1/")) {
        // معاينة السنة الأولى تصل متأخرة.
        return new Promise((resolve) => {
          resolveYear1 = resolve;
        }) as never;
      }
      return Promise.resolve(previewOf("2026") as never);
    }
    if (path.startsWith("/core/fiscal-years/")) return Promise.resolve(years as never);
    return Promise.resolve([] as never);
  });
  vi.mocked(apiPost).mockResolvedValue({ id: 2, closing_entry_number: "JV-1" } as never);
});

describe("السنوات المالية — معاينة وإقفال", () => {
  it("رد المعاينة المتأخر لا يطمس معاينة السنة المختارة، والإقفال يروح للسنة المعروضة", async () => {
    render(
      <MemoryRouter>
        <FiscalYearsPage />
      </MemoryRouter>,
    );
    const previewButtons = await screen.findAllByRole("button", { name: "معاينة الإقفال" });
    fireEvent.click(previewButtons[0]); // السنة 2025 — طلب معلّق
    fireEvent.click(previewButtons[1]); // السنة 2026 — يصل أولًا

    // زر الإقفال يظهر بعد وصول معاينة السنة 2026.
    const closeButton = await screen.findByRole("button", { name: "تأكيد الإقفال" });
    // رد 2025 يصل الآن: يجب أن يُهمل ولا يبدّل السنة المعروضة.
    resolveYear1(previewOf("2025"));
    await waitFor(() => expect(screen.getByRole("button", { name: "تأكيد الإقفال" })).toBeTruthy());

    fireEvent.click(closeButton);
    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(1));
    expect(String(vi.mocked(apiPost).mock.calls[0][0])).toContain("/core/fiscal-years/2/close/");
  });
});
