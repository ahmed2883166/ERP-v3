// بند ٤ (المنخفض): فلتر «إظهار الأرصدة الصفرية» في شاشة أعمار الذمم الدائنة.
// الفلتر يُطبَّق على الخادم (include_zero=1) والصف الصفري يعلن صفرًا صريحًا.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
import { ApAgingPage } from "../Reports";

const buckets = { current: 0, "1_30": 1000, "31_60": 0, "61_90": 0, over_90: 0 };

function payload(includeZero: boolean) {
  const suppliers = [
    {
      supplier_name: "مورّد قائم",
      ...buckets,
      total: 1000,
      advances: 0,
      net_total: 1000,
      overdue: 0,
      zero_balance: false,
    },
  ];
  if (includeZero) {
    suppliers.push({
      supplier_name: "مورّد مسدَّد",
      current: 0,
      "1_30": 0,
      "31_60": 0,
      "61_90": 0,
      over_90: 0,
      total: 0,
      advances: 0,
      net_total: 0,
      overdue: 0,
      zero_balance: true,
    });
  }
  return {
    buckets,
    total: 1000,
    advances: 0,
    net_total: 1000,
    overdue: 0,
    suppliers,
  };
}

describe("شاشة أعمار الذمم الدائنة — الأرصدة الصفرية", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
  });

  it("افتراضيًا: بلا include_zero، والمورد الصفري غير ظاهر", async () => {
    vi.mocked(apiGet).mockResolvedValue(payload(false) as never);
    render(
      <MemoryRouter>
        <ApAgingPage />
      </MemoryRouter>,
    );
    await screen.findByText("مورّد قائم");
    expect(screen.queryByText("مورّد مسدَّد")).toBeNull();
    const urls = vi.mocked(apiGet).mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("include_zero"))).toBe(false);
  });

  it("بتشغيل الفلتر: الطلب يحمل include_zero=1 والصف الصفري يعلن «رصيد صفر»", async () => {
    vi.mocked(apiGet).mockResolvedValue(payload(false) as never);
    render(
      <MemoryRouter>
        <ApAgingPage />
      </MemoryRouter>,
    );
    await screen.findByText("مورّد قائم");

    vi.mocked(apiGet).mockResolvedValue(payload(true) as never);
    fireEvent.click(screen.getByLabelText("إظهار الأرصدة الصفرية"));

    await screen.findByText("مورّد مسدَّد");
    const urls = vi.mocked(apiGet).mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes("include_zero=1"))).toBe(true);
    // الصف الصفري يقول «رصيد صفر» بدل «متأخر: 0» حتى لا يُقرأ بيانات ناقصة.
    expect(screen.getByText("رصيد صفر")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("مورّد قائم")).toBeTruthy());
  });
});
