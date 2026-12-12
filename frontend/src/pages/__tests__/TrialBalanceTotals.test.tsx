// S3-04: إجمالي حركة الفترة يُحسب من الصفوف عندما لا يعيده الخادم،
// بدل أن يظهر صفرًا.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn() };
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

import { apiGet } from "../../api";
import TrialBalancePage from "../TrialBalance";

describe("TrialBalancePage — إجمالي الحركة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockReset();
  });

  it("يجمع الحركة من الصفوف عندما لا تصل إجماليات من الخادم", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      rows: [
        { account: "الصندوق", code: "1001", kind: "asset", movement_debit: "1500.00", movement_credit: "0" },
        { account: "الموردون", code: "2001", kind: "liability", movement_debit: "0", movement_credit: "900.00" },
      ],
      totals: {},
    });
    render(<MemoryRouter><TrialBalancePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText("الصندوق")).toBeInTheDocument());
    const footer = document.querySelector("tfoot")!;
    expect(footer.textContent).toContain("1,500.00");
    expect(footer.textContent).toContain("900.00");
  }, 30000);

  it("يستخدم إجمالي الحركة القادم من الخادم عندما يوجد", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      rows: [{ account: "الصندوق", code: "1001", kind: "asset", movement_debit: "1500.00", movement_credit: "0" }],
      totals: { movement: { debit: "2000.00", credit: "2000.00" } },
    });
    render(<MemoryRouter><TrialBalancePage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText("الصندوق")).toBeInTheDocument());
    const footer = document.querySelector("tfoot")!;
    expect(footer.textContent).toContain("2,000.00");
  }, 30000);
});
