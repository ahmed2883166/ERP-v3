// ميزان المراجعة بسنة مقارنة: كان شاشة مستقلة برابط؛ صار خيارًا جوه شاشة
// الميزان نفسها (٢٧/١٢) — نفس الـAPI (`compare_year=`) ونفس أعمدة
// المقارنة، بلا مسار مكرر ولا شاشة تانية لنفس التقرير.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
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

import { apiGet } from "../../api";
import TrialBalancePage from "../TrialBalance";

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiGet).mockImplementation(() =>
    Promise.resolve({
      rows: [],
      totals: {
        opening_debit: "0",
        opening_credit: "0",
        movement_debit: "0",
        movement_credit: "0",
        closing_debit: "0",
        closing_credit: "0",
        debit: "0",
        credit: "0",
        prior_debit: "0",
        prior_credit: "0",
      },
      date_from: "2026-03-01",
      date_to: "2026-03-31",
      compare_year: 2025,
    } as never),
  );
});

describe("ميزان المراجعة — المقارنة بسنة سابقة", () => {
  it("الخيار موجود جوه الشاشة (مش رابط لشاشة تانية)", async () => {
    window.history.pushState({}, "", "/?date_from=2026-03-01&date_to=2026-03-31");
    render(
      <MemoryRouter>
        <TrialBalancePage />
      </MemoryRouter>,
    );
    expect(await screen.findByLabelText("مقارنة بسنة سابقة")).toBeTruthy();
    // الرابط القديم للشاشة المستقلة ما بقاش موجود.
    expect(screen.queryByRole("link", { name: "مقارنة بسنة سابقة" })).toBeNull();
  });

  it("بتشغيل الخيار تُطلب سنة المقارنة بنفس فترة الشاشة", async () => {
    window.history.pushState({}, "", "/?date_from=2026-03-01&date_to=2026-03-31");
    render(
      <MemoryRouter>
        <TrialBalancePage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByLabelText("مقارنة بسنة سابقة"));
    expect(await screen.findByText(/ميزان المراجعة — مقارنة/)).toBeTruthy();
    const urls = vi.mocked(apiGet).mock.calls.map((call) => String(call[0]));
    expect(urls.some((url) => url.includes("compare_year="))).toBe(true);
    expect(urls.some((url) => url.includes("date_from=2026-03-01"))).toBe(true);
    expect(urls.some((url) => url.includes("date_to=2026-03-31"))).toBe(true);
  });
});
