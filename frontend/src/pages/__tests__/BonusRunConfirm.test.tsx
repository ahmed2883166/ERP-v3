// S2-08: اعتماد دورة الحوافز يحتاج تأكيدًا صريحًا.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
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

import { apiGet, apiPost } from "../../api";
import BonusRunsPage from "../hr/BonusRuns";

const draftRun = {
  id: 9,
  title: "حوافز نهاية العام",
  component_name: "حافز",
  scope: "all",
  calculation: "fixed",
  value: "500",
  status: "draft",
  total_amount: "5000.00",
  lines: [],
};

describe("BonusRunsPage — تأكيد الاعتماد", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/hr/bonus-runs/")) return Promise.resolve([draftRun]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  it("لا تعتمد عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/hr/bonus-runs"]}>
        <BonusRunsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "اعتماد" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تعتمد بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    render(
      <MemoryRouter initialEntries={["/hr/bonus-runs"]}>
        <BonusRunsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "اعتماد" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/hr/bonus-runs/9/approve/", {}));
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("حوافز نهاية العام");
  }, 30000);
});
