// الطباعة تطبع ما على الشاشة: خيارات التقرير (مستوى التفصيل والحسابات
// الصفرية) على شاشة التقرير نفسها، وزر «طباعة» يطبع الورقة التي يراها
// المستخدم بلا نافذة معاينة وبلا نافذة إعدادات.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiPut: vi.fn(),
    apiDelete: vi.fn(),
  };
});
vi.mock("../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../api";
import { BalanceSheetPage } from "../pages/Reports";
import TrialBalancePage from "../pages/TrialBalance";

const mockedGet = vi.mocked(apiGet);

/** ميزانية بسطور حقيقية: حساب برصيد، حساب صفري، وحساب مجمع تحت أصله. */
const BALANCE_SHEET = {
  assets: "150000.00",
  liabilities: "50000.00",
  equity: "60000.00",
  net_income: "40000.00",
  total_equity: "100000.00",
  difference: "0.00",
  balanced: true,
  sections: [
    {
      key: "current_assets",
      label: "أصول متداولة",
      total: "150000.00",
      lines: [
        { code: "1000", name: "النقدية بالخزينة", balance: "100000.00", level: 1 },
        { code: "1010", name: "البنك الأهلي", balance: "50000.00", level: 1 },
        { code: "1020", name: "حساب بلا حركة", balance: "0.00", is_zero: true, level: 1 },
      ],
    },
    {
      key: "current_liabilities",
      label: "خصوم متداولة",
      total: "50000.00",
      lines: [{ code: "2100", name: "الموردون", balance: "50000.00", level: 1 }],
    },
    {
      key: "equity",
      label: "حقوق الملكية",
      total: "60000.00",
      lines: [{ code: "3100", name: "رأس المال", balance: "60000.00", level: 1 }],
    },
  ],
};

const TRIAL_BALANCE = {
  rows: [
    {
      account: "النقدية بالخزينة",
      code: "1000",
      kind: "asset",
      opening_balance: "1000.00",
      opening_debit: "1000.00",
      opening_credit: "0.00",
      movement_debit: "200.00",
      movement_credit: "0.00",
      closing_balance: "1200.00",
      closing_debit: "1200.00",
      closing_credit: "0.00",
    },
  ],
  totals: { debit: 1200, credit: 1200 },
};

function routeGet() {
  mockedGet.mockImplementation(async (url: string) => {
    const path = String(url);
    if (path.includes("/reports/balance-sheet/")) return structuredClone(BALANCE_SHEET);
    if (path.includes("/accounting/trial-balance/")) return structuredClone(TRIAL_BALANCE);
    if (path.includes("/printing/company-header/"))
      return { name: "شركة النور للتجارة", tax_number: "123-456-789", address: "طنطا" };
    if (path.includes("/core/branches/")) return [];
    return {};
  });
}

/** نصوص صفوف الجدول المعروض على الشاشة، بلا مسافات زائدة. */
function screenRows(): string[] {
  const table = document.querySelector(".screen-statement");
  if (!table) return [];
  return Array.from(table.querySelectorAll("tbody tr")).map((row) =>
    (row.textContent ?? "").replace(/\s+/g, " ").trim(),
  );
}

/** نصوص صفوف الورقة المركّبة للطباعة (صفحات الورقة لا نسخة القياس). */
function printedRows(): string[] {
  const pages = document.querySelectorAll(".report-print-host .stmt-page");
  const rows: string[] = [];
  pages.forEach((page) => {
    page.querySelectorAll(".stmt-table tbody tr").forEach((row) => {
      rows.push((row.textContent ?? "").replace(/\s+/g, " ").trim());
    });
  });
  return rows;
}

beforeEach(() => {
  mockedGet.mockReset();
  routeGet();
  // نافذة الطباعة نفسها ليست موضوع الاختبار: نمنع فتحها ونسجّل النداء.
  vi.spyOn(window, "print").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("طباعة التقارير: الخيارات على الشاشة والطباعة تطبع المعروض", () => {
  it("الميزانية: خيارات العرض ظاهرة على الشاشة لا في نافذة الطباعة", async () => {
    render(
      <MemoryRouter>
        <BalanceSheetPage />
      </MemoryRouter>,
    );
    expect(await screen.findByLabelText("مستوى التفصيل")).toBeInTheDocument();
    expect(screen.getByLabelText("إظهار الحسابات الصفرية")).toBeInTheDocument();
    // «الأعمدة» و«التوقيعات» لا تؤثر في ورقة القوائم، فلا تُعرض أصلاً.
    expect(screen.queryByLabelText("الأعمدة")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("التوقيعات")).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("الميزانية: زر الطباعة يطبع الورقة مباشرة بلا أي نافذة", async () => {
    render(
      <MemoryRouter>
        <BalanceSheetPage />
      </MemoryRouter>,
    );
    await screen.findByLabelText("مستوى التفصيل");
    fireEvent.click(screen.getByRole("button", { name: "طباعة / PDF" }));
    await waitFor(() =>
      expect(document.querySelector(".report-print-host .print-area")).not.toBeNull(),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText(/معاينة الطباعة/)).not.toBeInTheDocument();
    await waitFor(() => expect(window.print).toHaveBeenCalled());
  });

  it("الميزانية: بنود الورقة هي بنود الشاشة بنفس الأرقام", async () => {
    render(
      <MemoryRouter>
        <BalanceSheetPage />
      </MemoryRouter>,
    );
    await screen.findByLabelText("مستوى التفصيل");
    const onScreen = screenRows();
    expect(onScreen.join(" | ")).toContain("النقدية بالخزينة");
    fireEvent.click(screen.getByRole("button", { name: "طباعة / PDF" }));
    await waitFor(() => expect(printedRows().length).toBeGreaterThan(0));
    expect(printedRows()).toEqual(onScreen);
  });

  it("الميزانية: اختيار «إجماليات المجموعات» يخفي البنود من الشاشة والورقة معًا", async () => {
    render(
      <MemoryRouter>
        <BalanceSheetPage />
      </MemoryRouter>,
    );
    const detail = await screen.findByLabelText("مستوى التفصيل");
    fireEvent.change(detail, { target: { value: "totals" } });
    await waitFor(() => expect(screenRows().join(" ")).not.toContain("النقدية بالخزينة"));
    fireEvent.click(screen.getByRole("button", { name: "طباعة / PDF" }));
    await waitFor(() => expect(printedRows().length).toBeGreaterThan(0));
    expect(printedRows().join(" ")).not.toContain("النقدية بالخزينة");
    expect(printedRows()).toEqual(screenRows());
  });

  it("الميزانية: الحساب الصفري مخفي افتراضيًا ويظهر في الشاشة والورقة معًا", async () => {
    render(
      <MemoryRouter>
        <BalanceSheetPage />
      </MemoryRouter>,
    );
    const zeros = await screen.findByLabelText("إظهار الحسابات الصفرية");
    expect(screenRows().join(" ")).not.toContain("حساب بلا حركة");
    fireEvent.click(zeros);
    await waitFor(() => expect(screenRows().join(" ")).toContain("حساب بلا حركة"));
    fireEvent.click(screen.getByRole("button", { name: "طباعة / PDF" }));
    await waitFor(() => expect(printedRows().length).toBeGreaterThan(0));
    expect(printedRows().join(" ")).toContain("حساب بلا حركة");
    expect(printedRows()).toEqual(screenRows());
  });

  it("ميزان المراجعة: الطباعة مباشرة بلا نافذة معاينة", async () => {
    render(
      <MemoryRouter>
        <TrialBalancePage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "طباعة / PDF" }));
    await waitFor(() =>
      expect(document.querySelector(".report-print-host .print-area")).not.toBeNull(),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(printedRows().join(" ")).toContain("النقدية بالخزينة");
  });
});

describe("حارس: لا خيارات طباعة داخل نافذة الطباعة في أي شاشة تقرير", () => {
  const pageSources = import.meta.glob("../pages/**/*.tsx", {
    query: "?raw",
    import: "default",
    eager: true,
  }) as Record<string, string>;

  it("لا شاشة تمرّر optionsBar لنافذة الطباعة", () => {
    const offenders = Object.entries(pageSources)
      .filter(([, source]) => source.includes("optionsBar"))
      .map(([key]) => key);
    expect(offenders).toEqual([]);
  });
});
