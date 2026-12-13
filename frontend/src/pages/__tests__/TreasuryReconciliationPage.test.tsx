// شاشة الخزينة: قسم مطابقة الخزينة يقرأ /treasury/accounts/reconciliation/
// ويظهر التحذير عند وجود فرق — الفرق من الخادم لا يُحسب في الواجهة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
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

import { apiGet } from "../../api";
import TreasuryPage from "../Treasury";

function mockApi(recon: unknown[]) {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/treasury/accounts/reconciliation/")) return Promise.resolve(recon);
    if (path.includes("/treasury/accounts/"))
      return Promise.resolve([
        { id: 1, name: "الصندوق الرئيسي", kind: "CASH", current_balance: 20000 },
      ]);
    if (path.includes("/currency/list/"))
      return Promise.resolve({
        base_currency: { id: 1, code: "EGP", name_ar: "جنيه مصري" },
        currencies: [],
      });
    return Promise.resolve([]);
  });
}

describe("TreasuryPage — مطابقة الخزينة في الواجهة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
  });

  it("تقرأ نقطة المطابقة وتعرض التحذير عند وجود فرق", async () => {
    mockApi([
      {
        treasury_account: 1,
        treasury_accounts: [1],
        name: "الصندوق الرئيسي",
        branch_id: null,
        gl_account_code: "1000",
        opening_balance: "0.00",
        current_balance: "20000.00",
        gl_balance: "25000.00",
        difference: "-5000.00",
        reconciled: false,
      },
    ]);

    render(
      <MemoryRouter initialEntries={["/treasury"]}>
        <TreasuryPage />
      </MemoryRouter>,
    );

    await waitFor(() =>
      expect(document.querySelector(".notice-box")).toBeTruthy(),
    );
    expect(vi.mocked(apiGet)).toHaveBeenCalledWith(
      "/treasury/accounts/reconciliation/?company=1",
    );
    expect(screen.getByText("(5,000.00)")).toBeTruthy();
  });

  it("لا تعرض تحذيرًا عندما تكون المطابقة صفرية", async () => {
    mockApi([
      {
        treasury_account: 1,
        treasury_accounts: [1],
        name: "الصندوق الرئيسي",
        branch_id: null,
        gl_account_code: "1000",
        opening_balance: "0.00",
        current_balance: "20000.00",
        gl_balance: "20000.00",
        difference: "0.00",
        reconciled: true,
      },
    ]);

    render(
      <MemoryRouter initialEntries={["/treasury"]}>
        <TreasuryPage />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText("1000")).toBeTruthy());
    expect(document.querySelector(".notice-box")).toBeNull();
  });
});
