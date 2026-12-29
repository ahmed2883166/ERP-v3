// دمج شاشتَي أعمار الذمم (المدينة/الدائنة) في «أعمار موحدة» (٢٧/١٢):
// - المحتوى ما ضاعش: شرائح العميل والمورد بتظهر بنفس الأعمدة (حالي · 1-30 ·
//   31-60 · 61-90 · +90 · مقدم/فائض · الإجمالي · الصافي) + سطر التسوية.
// - فلتر «إظهار الأرصدة الصفرية» اللي كان في شاشة الدائنة انتقل معه
//   (include_zero على الخادم) والصف الصفري بيعلن «رصيد صفر» صريحًا.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiDownload: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet } from "../../api";
import { UnifiedAgingPage } from "../reports/UnifiedAging";

const row = (name: string, total: number, extra: Record<string, unknown> = {}) => ({
  partner_id: name.length,
  partner_name: name,
  current: 0,
  "1_30": total,
  "31_60": 0,
  "61_90": 0,
  over_90: 0,
  total,
  advances: 0,
  net_total: total,
  overdue: 0,
  zero_balance: false,
  ...extra,
});

const settlement = (code: string) => ({
  account_code: code,
  direction: code === "1100" ? "مدين" : "دائن",
  rows_total: "1000.00",
  subledger_total: "1000.00",
  unallocated: "0.00",
  ledger_balance: "1000.00",
  ledger_debit_balance: "1000.00",
  basis: "دفتر الأستاذ",
  note: "",
  reconciled: true,
});

function payload(includeZero: boolean) {
  const suppliers = [row("مورّد قائم", 1000)];
  if (includeZero) suppliers.push(row("مورّد مسدَّد", 0, { zero_balance: true }));
  return {
    as_of: "2026-12-27",
    unallocated_total: "0.00",
    subcontractor_2000: "0.00",
    settlement: [settlement("1100"), settlement("2000")],
    sides: [
      {
        key: "ar",
        title: "أعمار الذمم المدينة",
        account_code: "1100",
        rows: [row("عميل نشط", 2000)],
        buckets: { current: "0.00", "1_30": "2000.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00" },
        total: "2000.00",
        advances: "0.00",
        net_total: "2000.00",
        overdue: "0.00",
        settlement: settlement("1100"),
      },
      {
        key: "ap",
        title: "أعمار الذمم الدائنة",
        account_code: "2000",
        rows: suppliers,
        buckets: { current: "0.00", "1_30": "1000.00", "31_60": "0.00", "61_90": "0.00", over_90: "0.00" },
        total: "1000.00",
        advances: "0.00",
        net_total: "1000.00",
        overdue: "0.00",
        settlement: settlement("2000"),
      },
    ],
  };
}

const renderPage = () =>
  render(
    <MemoryRouter>
      <UnifiedAgingPage />
    </MemoryRouter>,
  );

describe("الأعمار الموحدة — بديل شاشتي الأعمار المدينة والدائنة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
  });

  it("يعرض جانبي العملاء والموردين بشرائحهم — محتوى الشاشتين القديمتين", async () => {
    vi.mocked(apiGet).mockResolvedValue(payload(false) as never);
    renderPage();
    await screen.findByText("عميل نشط");
    await screen.findByText("مورّد قائم");
    // عناوين الجانبين + سطر التسوية الرقابي
    expect(screen.getByText(/أعمار الذمم المدينة — حساب 1100/)).toBeTruthy();
    expect(screen.getByText(/أعمار الذمم الدائنة — حساب 2000/)).toBeTruthy();
    // شرائح العمر ظاهرة كأعمدة (نفس أعمدة الشاشة القديمة)
    expect(screen.getAllByText("31–60").length).toBeGreaterThan(0);
    expect(screen.getAllByText("+90").length).toBeGreaterThan(0);
  });

  it("افتراضيًا: بلا include_zero، والمورد الصفري غير ظاهر", async () => {
    vi.mocked(apiGet).mockResolvedValue(payload(false) as never);
    renderPage();
    await screen.findByText("مورّد قائم");
    expect(screen.queryByText("مورّد مسدَّد")).toBeNull();
    const urls = vi.mocked(apiGet).mock.calls.map((call) => String(call[0]));
    expect(urls.some((url) => url.includes("include_zero"))).toBe(false);
  });

  it("بتشغيل الفلتر: الطلب يحمل include_zero=1 والصف الصفري يعلن «رصيد صفر»", async () => {
    vi.mocked(apiGet).mockResolvedValue(payload(false) as never);
    renderPage();
    await screen.findByText("مورّد قائم");

    vi.mocked(apiGet).mockResolvedValue(payload(true) as never);
    fireEvent.click(screen.getByLabelText("إظهار الأرصدة الصفرية"));

    await screen.findByText("مورّد مسدَّد");
    const urls = vi.mocked(apiGet).mock.calls.map((call) => String(call[0]));
    expect(urls.some((url) => url.includes("include_zero=1"))).toBe(true);
    expect(screen.getByText("رصيد صفر")).toBeTruthy();
  });
});
