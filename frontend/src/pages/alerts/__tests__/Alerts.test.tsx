import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AlertsPage } from "../Alerts";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
  };
});
vi.mock("../../../permissions", () => ({
  usePermissions: () => ({
    roles: ["admin"],
    permissions: ["alerts:view", "alerts:manage"],
    loading: false,
    hasPerm: (code: string) => code === "alerts:view" || code === "alerts:manage",
  }),
}));
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    token: "test",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet } from "../../../api";

const alertsPayload = {
  as_of: "2026-12-05",
  total: 2,
  counts: { danger: 1, warning: 1, info: 0 },
  alerts: [
    {
      kind: "cheque",
      severity: "danger",
      title: "شيك مستحق",
      detail: "شيك 5000 مستحق اليوم",
      amount: 5000,
      link: "/cheques",
    },
    {
      kind: "custody",
      severity: "warning",
      title: "عهدة متأخرة",
      detail: "عهدة أحمد متأخرة 3 أيام",
      amount: null,
      link: "/custody",
    },
  ],
};

describe("AlertsPage (بيانات مزيفة من API)", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/alerts/list/")) return Promise.resolve(alertsPayload);
      if (path.includes("due-periods")) return Promise.resolve({ setting: null, periods: [] });
      if (path.includes("/alerts/tax-settings/")) return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
  });

  it("يعرض التنبيهات الواردة من API مع عدّادها وشدّتها", async () => {
    render(
      <MemoryRouter>
        <AlertsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("شيك مستحق")).toBeInTheDocument());
    expect(screen.getByText("عهدة متأخرة")).toBeInTheDocument();
    expect(screen.getByText("عاجل")).toBeInTheDocument();
    expect(screen.getByText("تحذير")).toBeInTheDocument();
    expect(screen.getByText(/2 تنبيهًا/)).toBeInTheDocument();
  });

  it("يعرض حالة «لا تنبيهات» عند total صفر", async () => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/alerts/list/"))
        return Promise.resolve({ as_of: "2026-12-05", total: 0, counts: { danger: 0, warning: 0, info: 0 }, alerts: [] });
      if (path.includes("due-periods")) return Promise.resolve({ setting: null, periods: [] });
      return Promise.resolve([]);
    });
    render(
      <MemoryRouter>
        <AlertsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("لا تنبيهات مفتوحة")).toBeInTheDocument());
  });

  it("يعرض خطأ عند فشل API", async () => {
    vi.mocked(apiGet).mockRejectedValue(new Error("تعذّر الاتصال"));
    render(
      <MemoryRouter>
        <AlertsPage />
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(screen.getAllByText(/تعذّر الاتصال/).length).toBeGreaterThan(0),
    );
  });
});
