import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import ReportsPage from "../Reports";

const disposal = {
  id: 7,
  asset: 3,
  asset_code: "AST-003",
  asset_name: "سيارة نقل",
  component: null,
  component_code: null,
  disposal_date: "2026-12-01",
  proceeds: 100000,
  accumulated_depreciation: 2000,
  net_book_value: 118000,
  gain: 0,
  loss: 18000,
  journal_entry: 11,
  journal_number: "JV-11",
  reversal_journal: null,
  reversed_at: null,
};

vi.mock("../../../api", () => ({
  assetsApi: {
    registerReport: vi.fn(),
    disposals: {
      list: vi.fn(),
      reverse: vi.fn(),
    },
    replacements: {
      list: vi.fn(),
    },
    depreciations: {
      list: vi.fn(),
    },
    assets: {
      schedule: vi.fn(),
    },
  },
  // مطابقة السجل بالأستاذ (دفعة ٤) تُقرأ بـapiGet: بلا تصديرها من الـmock
  // تفشل الشاشة بـ"No apiGet export is defined on the mock".
  apiGet: vi.fn(() => Promise.resolve({ rows: [], unmapped: [], matches: true })),
  companyIdOf: () => 1,
  fmtMoney: (value: unknown) => String(value ?? 0),
}));

vi.mock("../../../auth", () => ({
  useAuth: () => ({ user: { id: 1, company: 1 } }),
}));

vi.mock("../../../permissions", () => ({
  usePermissions: () => ({ hasPerm: () => true }),
}));

import { assetsApi } from "../../../api";

describe("ReportsPage — عكس استبعاد الأصل", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(assetsApi.registerReport).mockResolvedValue({
      rows: [],
      totals: { cost: "0", accumulated: "0", net_book_value: "0" },
    });
    vi.mocked(assetsApi.disposals.list).mockResolvedValue([disposal]);
    vi.mocked(assetsApi.replacements.list).mockResolvedValue([]);
    vi.mocked(assetsApi.depreciations.list).mockResolvedValue([]);
    vi.mocked(assetsApi.disposals.reverse).mockResolvedValue({
      ...disposal,
      reversal_journal: 12,
      reversed_at: "2026-12-07T00:00:00Z",
    });
  });

  it("يطلب تأكيدًا ثم يعكس الاستبعاد ويحدّث حالته", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<ReportsPage />);

    fireEvent.click(
      await screen.findByRole("button", { name: "عكس الاستبعاد" }),
    );

    expect(confirm).toHaveBeenCalledWith(
      expect.stringContaining("عكس استبعاد الأصل AST-003؟"),
    );
    await waitFor(() =>
      expect(assetsApi.disposals.reverse).toHaveBeenCalledWith(7),
    );
    expect(
      await screen.findByText("تم عكس الاستبعاد وترحيل القيد العكسي."),
    ).toBeInTheDocument();
    expect(screen.getByText("معكوس")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "عكس الاستبعاد" }),
    ).not.toBeInTheDocument();
  });

  it("لا ينادي العكس عند إلغاء التأكيد", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<ReportsPage />);

    fireEvent.click(
      await screen.findByRole("button", { name: "عكس الاستبعاد" }),
    );

    expect(assetsApi.disposals.reverse).not.toHaveBeenCalled();
    expect(screen.getByText("ساري")).toBeInTheDocument();
  });

  it("لا يعرض زر العكس لاستبعاد معكوس أصلًا", async () => {
    vi.mocked(assetsApi.disposals.list).mockResolvedValue([
      { ...disposal, reversal_journal: 12 },
    ]);
    render(<ReportsPage />);

    expect(await screen.findByText("معكوس")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "عكس الاستبعاد" }),
    ).not.toBeInTheDocument();
  });
});
