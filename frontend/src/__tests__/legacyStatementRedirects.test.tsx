// حراس مسارات الكشوف القديمة (٢٧/١٢): الشاشات الأربع اتوحّدت فى
// `/reports/statement`، والمسارات القديمة لازم تفضل حيّة بتحوّل للشاشة
// الموحّدة بنوع طرفها — وإلا الإشارات المرجعية والروابط الخارجية بتوصل
// لصفحة فاضية (ده اللى وقّف e2e بتاع الكشف).
import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";

import { LegacyRedirect, StatementRedirect } from "../components/StatementRedirect";

const appSource = (
  import.meta.glob("../App.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>
)["../App.tsx"];

function ShowLocation() {
  const location = useLocation();
  return <div data-testid="loc">{`${location.pathname}${location.search}`}</div>;
}

const at = (entry: string, party: string) =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path={entry.split("?")[0]} element={<StatementRedirect party={party} />} />
        <Route path="/reports/statement" element={<ShowLocation />} />
      </Routes>
    </MemoryRouter>,
  );

/** تحويل عام: المسار القديم → الشاشة الجديدة (وبارامترات الرابط محفوظة). */
const atLegacy = (entry: string, to: string, params?: Record<string, string>) =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path={entry.split("?")[0]} element={<LegacyRedirect to={to} params={params} />} />
        <Route path="*" element={<ShowLocation />} />
      </Routes>
    </MemoryRouter>,
  );

describe("مسارات الكشوف القديمة بتحوّل للشاشة الموحّدة", () => {
  it("كشف عميل/مورد قديم → /reports/statement?party=partner", () => {
    at("/reports/partner-statement", "partner");
    expect(screen.getByTestId("loc").textContent).toBe("/reports/statement?party=partner");
  });

  it("كشف المريض القديم → نوع مريض", () => {
    at("/reports/patient-statement", "patient");
    expect(screen.getByTestId("loc").textContent).toBe("/reports/statement?party=patient");
  });

  it("كشف مقاول الباطن القديم → نوع مقاول", () => {
    at("/reports/subcontractor-statement", "subcontractor");
    expect(screen.getByTestId("loc").textContent).toBe("/reports/statement?party=subcontractor");
  });

  it("بارامترات الرابط القديم بتتحفظ (فرع/بحث)", () => {
    at("/reports/partner-statement?branch=2&search=نور", "partner");
    const search = screen.getByTestId("loc").textContent ?? "";
    expect(search).toContain("/reports/statement?");
    expect(search).toContain("branch=2");
    expect(search).toContain("party=partner");
  });

  it("لو الرابط فيه نوع طرف بالفعل، بيتحترم ومش بيتغير", () => {
    at("/reports/patient-statement?party=employee", "patient");
    expect(screen.getByTestId("loc").textContent).toBe("/reports/statement?party=employee");
  });

  it("المسارات الثلاثة مسجّلة فى App.tsx على التحويل", () => {
    for (const path of ["/reports/partner-statement", "/reports/patient-statement", "/reports/subcontractor-statement"]) {
      expect(appSource).toContain(`path="${path}"`);
    }
    expect(appSource.match(/StatementRedirect/g)?.length ?? 0).toBeGreaterThanOrEqual(3);
  });
});

// كل شاشة اتشالت أو اتوحّدت فى الدفعة (٢٧/١٢) لازم مسارها القديم يفضل حى
// ويحوّل لبديله — مش بس الكشوف. ده اللى وقّف CI على /assets/reports.
const REMOVED_ROUTES: Array<[string, string, Record<string, string> | undefined, string]> = [
  ["/reports/ar-aging", "/reports/unified-aging", undefined, "/reports/unified-aging"],
  ["/reports/ap-aging", "/reports/unified-aging", undefined, "/reports/unified-aging"],
  ["/retail/stock", "/reports/stock", undefined, "/reports/stock"],
  ["/retail/stock-movements", "/reports/stock-ledger", undefined, "/reports/stock-ledger"],
  ["/reports/trial-balance-comparison", "/accounting/trial-balance", undefined, "/accounting/trial-balance"],
  ["/contracting/cost-report", "/reports/project-profitability", undefined, "/reports/project-profitability"],
  ["/hr/annual-ledger", "/reports/statement", { party: "employee" }, "/reports/statement?party=employee"],
  ["/assets/reports", "/assets/register", undefined, "/assets/register"],
];

describe("كل مسار اتشال فى الدفعة بقى تحويل حى", () => {
  it.each(REMOVED_ROUTES)("%s → %s", (from, to, params, expected) => {
    atLegacy(from, to, params);
    expect(screen.getByTestId("loc").textContent).toBe(expected);
  });

  it("بارامترات الرابط القديم بتتحفظ مع التحويل العام", () => {
    atLegacy("/assets/reports?branch=3", "/assets/register");
    expect(screen.getByTestId("loc").textContent).toBe("/assets/register?branch=3");
  });

  it("كل المسارات القديمة مسجّلة فى App.tsx", () => {
    for (const [from] of REMOVED_ROUTES) {
      expect(appSource).toContain(`path="${from}"`);
    }
  });
});
