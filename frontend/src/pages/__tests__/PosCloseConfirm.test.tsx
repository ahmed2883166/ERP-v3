// S2-10: إغلاق وردية الكاشير يحتاج تأكيدًا صريحًا.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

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
import PosPage from "../Pos";

const session = {
  id: 21,
  status: "OPEN",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  treasury_account: 2,
  treasury_account_name: "خزينة الكاشير",
  opening_balance: "500.00",
};

describe("PosPage — تأكيد إغلاق الوردية", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/retail/pos-sessions/")) return Promise.resolve([session]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ ...session, status: "CLOSED", expected_cash: "1500.00", counted_cash: "1480.00", cash_difference: "-20.00" });
    vi.spyOn(window, "confirm").mockReset();
  });

  const fillCounted = async () => {
    render(<PosPage />);
    const input = await screen.findByLabelText("النقدية المعدودة عند الإغلاق");
    fireEvent.change(input, { target: { value: "1480" } });
    return screen.getByRole("button", { name: "إغلاق الجلسة" });
  };

  it("لا تغلق الوردية عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    const button = await fillCounted();
    fireEvent.click(button);
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تغلق الوردية بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    const button = await fillCounted();
    fireEvent.click(button);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/retail/pos-sessions/21/close/", { counted_cash: 1480 }),
    );
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("1,480.00");
  }, 30000);
});
