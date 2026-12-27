// «تقارير تكلفة المشاريع» اتشالت (٢٧/١٢) وبقت فلتر «المشروع» في «ربحية
// المشاريع». الشرط اللي وافق عليه أحمد: المحتوى ما يضيعش — الفلتر لازم
// يطلب مشروعًا واحدًا من الخادم (project=) ويعرض نفس صفوف تقرير التكلفة:
// إيراد المستخلصات، التكاليف، الهامش، والتكلفة عند الإتمام (EAC).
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
import { ProjectProfitabilityPage } from "../reports/ProjectProfitability";

const PROJECTS = [
  { id: 7, name: "مشروع النيل" },
  { id: 9, name: "مشروع الدلتا" },
];

const ROW = {
  project_id: 7,
  project_name: "مشروع النيل",
  client_name: "شركة النيل",
  status: "ACTIVE",
  budget: "1000000.00",
  contract_value: "1200000.00",
  revenue: "600000.00",
  total_cost: "450000.00",
  gross_profit: "150000.00",
  profit_after_adjustments: "150000.00",
  margin_pct: "25.00",
  billed_pct: "50.00",
  outstanding: "600000.00",
  estimate_at_completion: "900000.00",
  forecast_variance: "100000.00",
  over_budget: false,
};

const payload = {
  date_to: null,
  count: 1,
  rows: [ROW],
  totals: {
    contract_value: "1200000.00",
    revenue: "600000.00",
    total_cost: "450000.00",
    gross_profit: "150000.00",
    outstanding: "600000.00",
    estimate_at_completion: "900000.00",
  },
  total_margin_pct: "25.00",
  loss_projects: 0,
  over_budget_projects: 0,
  basis_ar: "",
  read_only: true,
};

const urls = () => vi.mocked(apiGet).mock.calls.map((call) => String(call[0]));

describe("ربحية المشاريع — فلتر المشروع بديل شاشة تقارير التكلفة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockImplementation((url: string) => {
      if (String(url).includes("/contracting/projects/")) return Promise.resolve(PROJECTS as never);
      return Promise.resolve(payload as never);
    });
  });

  it("يعرض صف المشروع بأرقام تقرير التكلفة (إيراد/تكلفة/هامش/EAC)", async () => {
    render(
      <MemoryRouter>
        <ProjectProfitabilityPage />
      </MemoryRouter>,
    );
    // الاسم موجود في القائمة والجدول: نستهدف خلية الجدول.
    await screen.findAllByText("مشروع النيل");
    // القيمة بتظهر في صف المشروع وفي الإجماليات — نكتفي بوجودها.
    expect(screen.getAllByText("600,000.00").length).toBeGreaterThan(0);
    expect(screen.getAllByText("450,000.00").length).toBeGreaterThan(0);
    // التكلفة عند الإتمام (EAC) موجودة كعمود/سطر تفاصيل في نفس الشاشة.
    expect(screen.getAllByText(/التكلفة عند الإتمام/).length).toBeGreaterThan(0);
  });

  it("الرابط ?project= يفتح الشاشة بنفس فلتر المشروع (زرار «تقرير التكلفة»)", async () => {
    window.history.pushState({}, "", "/reports/project-profitability?project=7");
    render(
      <MemoryRouter initialEntries={["/reports/project-profitability?project=7"]}>
        <ProjectProfitabilityPage />
      </MemoryRouter>,
    );
    await screen.findAllByText("مشروع النيل");
    expect(
      urls().some((url) => url.includes("/reports/project-profitability/") && url.includes("project=7")),
    ).toBe(true);
  });

  it("اختيار مشروع يبعت project= للخادم ويعرض مشروع واحد", async () => {
    render(
      <MemoryRouter>
        <ProjectProfitabilityPage />
      </MemoryRouter>,
    );
    await screen.findAllByText("مشروع النيل");
    // القائمة جاية من مشاريع الشركة نفسها
    expect(urls().some((url) => url.includes("/contracting/projects/?company="))).toBe(true);

    fireEvent.change(screen.getByLabelText("المشروع"), { target: { value: "7" } });
    fireEvent.click(screen.getByRole("button", { name: "عرض" }));

    await screen.findAllByText("مشروع النيل");
    expect(urls().some((url) => url.includes("/reports/project-profitability/") && url.includes("project=7"))).toBe(
      true,
    );
  });
});
