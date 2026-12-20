// بند ٢٤٤: ميزان المراجعة بسنة مقارنة — الرابط القديم كان يحوّل للميزان
// العادي (حركة فترة واحدة بلا مقارنة). الشاشة الآن تعرض المقارنة، وتأخذ
// الفترة من الرابط، والميزان العادي يعطي مدخلًا صريحًا لها.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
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
import { TrialBalanceComparisonPage } from "../reports/TrialBalanceComparison";

beforeEach(() => {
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

describe("ميزان المراجعة — المقارنة", () => {
  it("الميزان العادي يعطي رابط مقارنة بنفس الفترة", async () => {
    window.history.pushState({}, "", "/?date_from=2026-03-01&date_to=2026-03-31");
    render(
      <MemoryRouter>
        <TrialBalancePage />
      </MemoryRouter>,
    );
    const link = await screen.findByRole("link", { name: "مقارنة بسنة سابقة" });
    expect(link.getAttribute("href")).toBe(
      "/reports/trial-balance-comparison?date_from=2026-03-01&date_to=2026-03-31",
    );
  });

  it("شاشة المقارنة تطلب سنة مقارنة بنفس الفترة القادمة من الرابط", async () => {
    window.history.pushState({}, "", "/reports/trial-balance-comparison?date_from=2026-03-01&date_to=2026-03-31");
    render(
      <MemoryRouter initialEntries={["/reports/trial-balance-comparison?date_from=2026-03-01&date_to=2026-03-31"]}>
        <TrialBalanceComparisonPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/ميزان المراجعة — مقارنة/)).toBeTruthy();
    const urls = vi.mocked(apiGet).mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("compare_year="))).toBe(true);
    expect(urls.some((u) => u.includes("date_from=2026-03-01"))).toBe(true);
    expect(urls.some((u) => u.includes("date_to=2026-03-31"))).toBe(true);
  });
});
