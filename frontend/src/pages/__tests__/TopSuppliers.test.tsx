// شاشة أكبر الموردين إنفاقًا: صافي مشتريات الفترة مرتّبًا، مع تنبيه يفرّق
// بينه وبين رصيد المورد المستحق.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../../auth", () => ({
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
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../../api";
import { TopSuppliersPage } from "../reports/TopSuppliers";

const report = {
  date_from: "2026-12-01",
  date_to: "2026-12-16",
  grand_total: "10000.00",
  rows: [
    { supplier_id: 1, supplier_name: "شركة الحديد المصرية", invoice_count: 3, total: "6000.00" },
    { supplier_id: 2, supplier_name: "موردو الأسمنت المتحدة", invoice_count: 1, total: "4000.00" },
  ],
};

describe("TopSuppliersPage — أكبر الموردين إنفاقًا", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockResolvedValue(report);
  });

  const renderPage = () => render(<TopSuppliersPage />);

  it("يقرأ التقرير بالفترة والحد الأقصى للموردين", async () => {
    renderPage();
    await waitFor(() => expect(apiGet).toHaveBeenCalled());
    const url = String(vi.mocked(apiGet).mock.calls[0][0]);
    expect(url).toContain("/reports/top-suppliers/");
    expect(url).toContain("date_from=");
    expect(url).toContain("limit=10");
  });

  it("يرتّب الموردين ويعرض صافي المشتريات والنسبة من الإجمالي", async () => {
    renderPage();
    expect(await screen.findByText("شركة الحديد المصرية")).toBeInTheDocument();
    expect(screen.getByText("موردو الأسمنت المتحدة")).toBeInTheDocument();
    // 6000 من 10000 = 60.00% و4000 = 40.00%
    expect(screen.getByText("60.00%")).toBeInTheDocument();
    expect(screen.getByText("40.00%")).toBeInTheDocument();
  });

  it("يعرض إجمالي الفترة وأعلى مورد في البطاقات", async () => {
    renderPage();
    await screen.findByText("شركة الحديد المصرية");
    const kpis = document.querySelector(".kpi-row")?.textContent ?? "";
    expect(kpis).toContain("10,000.00");
    expect(kpis).toContain("4");
    expect(kpis).toContain("6,000.00");
  });

  it("ينبّه إن الرقم صافي مشتريات لا رصيد مستحق", async () => {
    renderPage();
    await screen.findByText("شركة الحديد المصرية");
    const notice = document.querySelector(".notice-box")?.textContent ?? "";
    expect(notice).toContain("صافي مشتريات الفترة");
    expect(notice).toContain("وليس رصيدًا");
    expect(notice).toContain("أعمار الدائنة");
  });

  it("يعيد الطلب عند تغيير عدد الموردين", async () => {
    renderPage();
    await screen.findByText("شركة الحديد المصرية");
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "عرض" }));
    await waitFor(() =>
      expect(
        vi.mocked(apiGet).mock.calls.some((call) => String(call[0]).includes("limit=20")),
      ).toBe(true),
    );
  });

  it("يعرض حالة فارغة واضحة بلا مشتريات", async () => {
    vi.mocked(apiGet).mockResolvedValue({ ...report, rows: [], grand_total: "0.00" });
    renderPage();
    expect(await screen.findByText("لا مشتريات مرحّلة في هذه الفترة.")).toBeInTheDocument();
  });
});
