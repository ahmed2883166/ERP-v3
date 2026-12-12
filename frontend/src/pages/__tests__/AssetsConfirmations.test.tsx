// S4-02 / S4-03 / S4-04: تأكيدات الأصول — إلغاء نقل أصل، تشغيل الإهلاك،
// اعتماد مطالبة تأمين وعكسه.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    // أدوات الأصول تُستدعى ككائنات من نفس الوحدة، فتُستبدل صراحةً.
    assetsApi: {
      ...original.assetsApi,
      runDepreciation: vi.fn(),
      depreciations: { list: vi.fn(() => Promise.resolve([])) },
    },
  };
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

import { apiGet, apiPost, apiPostNoBody, assetsApi } from "../../api";
import DepreciationPage from "../assets/Depreciation";
import TransfersPage from "../assets/Transfers";
import InsuranceClaimsPage from "../assets/InsuranceClaims";

const movement = {
  id: 5,
  document_number: "AM-0005",
  movement_date: "2026-12-01",
  asset_code: "FA-1",
  asset_name: "سيارة نقل",
  from_branch_name: "الفرع الرئيسي",
  to_branch_name: "فرع طنطا",
  reason: "نقل",
  status: "OPEN",
};

const claim = {
  id: 9,
  asset_code: "FA-1",
  asset_name: "سيارة نقل",
  status: "SUBMITTED",
  status_label: "مقدمة",
  claimed_amount: "20000",
  approved_amount: "0",
  outstanding_amount: "20000",
  collections: [],
};

describe("DepreciationPage — تأكيد تشغيل الإهلاك", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockResolvedValue([]);
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ assets_posted: 1, assets_skipped: 0, total_amount: "100", posted: [], errors: [] });
    vi.mocked(apiGet).mockResolvedValue([]);
    vi.spyOn(window, "confirm").mockReset();
  });

  it("لا تشغّل الإهلاك عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/assets/depreciation/run"]}>
        <DepreciationPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "تشغيل الإهلاك" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(assetsApi.runDepreciation).not.toHaveBeenCalled();
  }, 30000);

  it("تشغّل الإهلاك بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    render(
      <MemoryRouter initialEntries={["/assets/depreciation/run"]}>
        <DepreciationPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "تشغيل الإهلاك" }));
    await waitFor(() =>
      expect(assetsApi.runDepreciation).toHaveBeenCalledWith({ year: expect.any(Number), month: expect.any(Number) }),
    );
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("إهلاك");
  }, 30000);
});

describe("TransfersPage — تأكيد إلغاء نقل الأصل", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/assets/movements/")) return Promise.resolve([movement]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({ ...movement, status: "CANCELLED" });
    vi.spyOn(window, "confirm").mockReset();
  });

  it("لا تلغي النقل عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/assets/movements"]}>
        <TransfersPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);

  it("تلغي النقل بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    render(
      <MemoryRouter initialEntries={["/assets/movements"]}>
        <TransfersPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/assets/movements/5/cancel/"),
    );
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("AM-0005");
  }, 30000);
});

describe("InsuranceClaimsPage — تأكيد اعتماد التعويض وعكسه", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/assets/insurance-claims/")) return Promise.resolve([claim]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ ...claim, status: "APPROVED" });
    vi.spyOn(window, "confirm").mockReset();
  });

  const openClaim = async () => {
    render(
      <MemoryRouter initialEntries={["/assets/insurance-claims"]}>
        <InsuranceClaimsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "إجراءات" }));
    const input = await screen.findByLabelText(/المبلغ المعتمد/);
    fireEvent.change(input, { target: { value: "18000" } });
    return screen.getByRole("button", { name: "اعتماد التعويض" });
  };

  it("لا تعتمد التعويض عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    const button = await openClaim();
    fireEvent.click(button);
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تعتمد التعويض بعد التأكيد ورسالة التأكيد تذكر المبلغ", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    const button = await openClaim();
    fireEvent.click(button);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/assets/insurance-claims/9/approve/", expect.objectContaining({ approved_amount: 18000 })),
    );
    expect(vi.mocked(window.confirm).mock.calls[0][0] as string).toContain("18,000.00");
  }, 30000);
});
