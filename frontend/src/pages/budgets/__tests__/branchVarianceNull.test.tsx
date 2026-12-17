// إثبات: تقرير موازنة الفرع يرجّع variance = null (المقارنة ملغاة لأن الموازنة
// على مستوى الشركة) → «—» وشرح النطاق ظاهر، وبلا أي علامة تجاوز.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
    hasCompanyPerm: () => true,
  }),
}));

import { apiGet } from "../../../api";
import { BudgetsPage } from "../Budgets";

const get = vi.mocked(apiGet);

const NOTE =
  "الموازنة معتمدة على مستوى الشركة؛ التقرير على فرع واحد فلا تُحسب مقارنة الانحراف.";

function mockReport(report: Record<string, unknown>) {
  get.mockImplementation((path: string) => {
    if (path.startsWith("/core/fiscal-years"))
      return Promise.resolve([
        { id: 1, name: "2026", start_date: "2026-01-01", end_date: "2026-12-31" },
      ] as never);
    if (path.startsWith("/accounting/accounts")) return Promise.resolve([] as never);
    if (path.startsWith("/budgets/report")) return Promise.resolve(report as never);
    return Promise.resolve([] as never);
  });
}

const branchRow = {
  account_code: "5100",
  account_name: "إيجار",
  kind: "expense",
  section: "expense",
  has_budget: true,
  budgeted: "1000.00",
  actual: "800.00",
  variance: null,
  variance_pct: null,
  overrun: false,
  unfavorable: false,
};

beforeEach(() => vi.clearAllMocks());

describe("تقرير موازنة الفرع — انحراف ملغى", () => {
  it("يعرض «—» وشرح النطاق بلا علامة تجاوز", async () => {
    mockReport({
      fiscal_year: "2026",
      up_to_month: null,
      date_from: "2026-01-01",
      date_to: "2026-12-31",
      scope: "branch",
      budget_scope: "company",
      comparable: false,
      scope_note: NOTE,
      rows: [branchRow],
      totals: {
        expense: { budgeted: "1000.00", actual: "800.00", variance: null },
        revenue: { budgeted: "0.00", actual: "0.00", variance: null },
        net: { budgeted: "0.00", actual: "0.00", variance: null },
      },
    });

    const { container } = render(
      <MemoryRouter initialEntries={["/budgets"]}>
        <BudgetsPage />
      </MemoryRouter>,
    );

    // شرح النطاق ظاهر كما أرسله الخادم.
    expect(await screen.findByText(NOTE)).toBeTruthy();
    // الانحراف «—» لا 0.00 ولا فراغ.
    const row = (await screen.findByText(/إيجار/)).closest("tr") as HTMLElement;
    const cells = Array.from(row.querySelectorAll("td")).map(
      (td) => td.textContent?.trim() ?? "",
    );
    // [الحساب، المخطط، الفعلي، الانحراف، الانحراف %، الحالة]
    expect(cells[3]).toBe("—");
    expect(cells[4]).toBe("—");
    expect(cells[5]).toBe("—");
    // لا علامة تجاوز ولا ادعاء «ضمن المخطط».
    expect(screen.queryByText("تجاوز")).toBeNull();
    expect(screen.queryByText("ضمن المخطط")).toBeNull();
    expect(container.querySelector(".row-danger")).toBeNull();
  });

  it("تقرير الشركة (بلا فرع) يعرض الانحراف الرقمي كالمعتاد", async () => {
    mockReport({
      fiscal_year: "2026",
      up_to_month: null,
      date_from: "2026-01-01",
      date_to: "2026-12-31",
      scope: "company",
      budget_scope: "company",
      comparable: true,
      scope_note: null,
      rows: [
        {
          ...branchRow,
          variance: "200.00",
          variance_pct: "20.00",
          unfavorable: true,
        },
      ],
      totals: {
        expense: { budgeted: "1000.00", actual: "1200.00", variance: "200.00" },
        revenue: { budgeted: "0.00", actual: "0.00", variance: "0.00" },
        net: { budgeted: "0.00", actual: "0.00", variance: "0.00" },
      },
    });

    render(
      <MemoryRouter initialEntries={["/budgets"]}>
        <BudgetsPage />
      </MemoryRouter>,
    );

    const row = (await screen.findByText(/إيجار/)).closest("tr") as HTMLElement;
    expect(row.textContent).toContain("200.00");
    expect(await screen.findByText("تجاوز")).toBeTruthy();
  });
});
