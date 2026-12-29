// بند ٢٢٤ (الشق الأول): تقارير الأصول كانت تعرض السجل والجدول والاستبعادات
// والاستبدالات، ولا تعرض حركة الإهلاك المرحّلة في فترة.
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    // مطابقة السجل بالأستاذ (دفعة ٤) صارت تقرأ apiGet؛ mock بلا قيمة
    // مرجعة يجعل useLoad يقرأ undefined.then فينفجر التست بلا علاقة بالشاشة.
    apiGet: vi.fn(() =>
      Promise.resolve({ rows: [], unmapped: [], matches: true }),
    ),
    apiPost: vi.fn(),
    assetsApi: {
      ...original.assetsApi,
      registerReport: vi.fn(() =>
        Promise.resolve({
          rows: [],
          totals: { cost: "0", accumulated: "0", net_book_value: "0" },
        }),
      ),
      disposals: { ...original.assetsApi.disposals, list: vi.fn(() => Promise.resolve([])) },
      replacements: { ...original.assetsApi.replacements, list: vi.fn(() => Promise.resolve([])) },
      depreciations: {
        ...original.assetsApi.depreciations,
        list: vi.fn(() =>
          Promise.resolve([
            {
              id: 1,
              asset: 5,
              asset_code: "A-1",
              asset_name: "سيارة نقل",
              period_date: "2026-12-31",
              amount: "500.00",
              is_partial: false,
              journal_number: "JV-9",
            },
            {
              id: 2,
              asset: 5,
              asset_code: "A-1",
              asset_name: "سيارة نقل",
              period_date: "2026-12-31",
              amount: "250.00",
              is_partial: true,
              journal_number: "JV-9",
            },
            {
              id: 3,
              asset: 6,
              asset_code: "A-2",
              asset_name: "حاسب",
              period_date: "2026-11-30",
              amount: "999.00",
              is_partial: false,
              journal_number: "JV-8",
            },
          ]),
        ),
      },
    },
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

import { assetsApi } from "../../api";
import DepreciationPage from "../assets/Depreciation";

describe("الإهلاك — حركة الإهلاك للفترة (انتقلت من تقارير الأصول)", () => {
  it("تجمع أقساط الشهر المختار على الأصل وتستبعد غيره", async () => {
    render(
      <MemoryRouter>
        <DepreciationPage />
      </MemoryRouter>,
    );
    const monthInput = (await screen.findByLabelText("الشهر")) as HTMLInputElement;
    fireEvent.change(monthInput, { target: { value: "2026-12" } });

    await waitFor(() => expect(screen.getByText(/إجمالي الإهلاك المرحّل في 12\/2026/)).toBeTruthy());
    // الفترة تُطلب من الخادم: لا نجيب كل أقساط الشركة ونفلتر في المتصفح.
    const periodCalls = vi
      .mocked(assetsApi.depreciations.list)
      .mock.calls.filter((call) => Boolean(call[1]));
    expect(periodCalls.at(-1)?.[1]).toMatchObject({ periodFrom: "2026-12-01", periodTo: "2026-12-31" });
    // 500 + 250 لشهر ديسمبر، والـ999 لشهر نوفمبر خارج الفترة.
    expect(screen.getAllByText(/750\.00/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/999\.00/)).toBeNull();
    expect(screen.getByText("سيارة نقل")).toBeTruthy();
    expect(screen.queryByText("حاسب")).toBeNull();
    // قسط واحد جزئي + قسط شهري على نفس الأصل = قسطان على قيد واحد.
    expect(screen.getAllByText(/2 قسطًا/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/1 قيدًا/).length).toBeGreaterThan(0);
  });
});
