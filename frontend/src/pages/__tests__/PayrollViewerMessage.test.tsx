// dec18: رسالة 403 للمشاهد تظهر في الشاشة نفسها — شاشة المرتبات.
// الاختبار يمرّ عبر fetch الحقيقي في api.ts (لا mock على apiGet) لأن
// hrApi يغلّف apiGet داخليًا، فالـmock على التصدير لا يصل إليه.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "viewer", role: "viewer", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => false }),
}));

import PayrollPage from "../hr/Payroll";

const DENIED =
  "شاشات المرتبات مستثناة من دور «مشاهدة فقط» بقرار من إعدادات الشركة — تحتاج صلاحية hr:view_payroll.";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("شاشة المرتبات — رسالة المشاهد", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("payroll-cycles")) return json({ detail: DENIED }, 403);
        return json([]);
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows the excluded-by-decision message on screen", async () => {
    render(
      <MemoryRouter>
        <PayrollPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText(/شاشات المرتبات مستثناة من دور «مشاهدة فقط»/)).toBeVisible();
    expect(screen.getByText(/hr:view_payroll/)).toBeVisible();
  });
});
