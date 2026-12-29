// S2-05: سداد الزكاة من الخزينة يحتاج تأكيدًا صريحًا قبل الترحيل.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPostNoBody: vi.fn() };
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
import { ZakatPage } from "../integrations/Zakat";
import { pickSearchOption } from "../../test/pickers";

const approvedReturn = {
  id: 4,
  period_start: "2026-01-01",
  period_end: "2026-12-31",
  base: "1000000.00",
  rate: "2.5",
  amount: "25000.00",
  status: "approved",
  status_display: "معتمد",
};

describe("ZakatPage — تأكيد السداد", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/integrations/zakat-returns/")) return Promise.resolve([approvedReturn]);
      if (path.includes("/treasury/accounts/")) return Promise.resolve([{ id: 3, name: "الخزينة الرئيسية" }]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  const openRow = async () => {
    render(
      <MemoryRouter initialEntries={["/integrations/zakat"]}>
        <ZakatPage />
      </MemoryRouter>,
    );
    // الخزينة بقت منتقي بحث: نكتب اسمها وننقر الخيار (٣ = الخزينة الرئيسية).
    const treasury = await screen.findByRole("combobox");
    pickSearchOption(treasury, "الخزينة الرئيسية");
    return screen.getByRole("button", { name: "سداد" });
  };

  it("لا تسدد عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    const button = await openRow();
    fireEvent.click(button);
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تسدد بعد التأكيد ورسالة التأكيد تذكر المبلغ والخزينة", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    const button = await openRow();
    fireEvent.click(button);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/integrations/zakat-returns/4/pay/", { treasury_account: 3 }),
    );
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("25,000.00");
    expect(message).toContain("الخزينة الرئيسية");
  }, 30000);
});
