// S4-01 (refinement): ترحيل عكس الاضمحلال وإلغاؤه يعرضان هوية المستند والمبلغ
// قبل الترحيل، ولا ينفذان إلا بعد التأكيد.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
    apiPatch: vi.fn(),
    apiDelete: vi.fn(),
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

import { apiGet, apiPostNoBody } from "../../api";
import AssetsPage from "../assets/Assets";

const asset = {
  id: 7,
  code: "FA-7",
  name_ar: "ماكينة تعبئة",
  status: "ACTIVE",
  category: 1,
  category_name: "آلات",
  branch: 1,
  purchase_date: "2025-01-01",
  original_cost: "100000",
  salvage_value: "0",
  useful_life_months: 60,
  method: "STRAIGHT_LINE",
  accumulated_depreciation: "10000",
  net_book_value: "90000",
  monthly_amount: "1500",
  is_acquired: true,
  acquisition_source: "PURCHASE",
};

const draftReversal = {
  id: 21,
  asset: 7,
  asset_code: "FA-7",
  asset_name: "ماكينة تعبئة",
  status: "DRAFT",
  event_date: "2026-12-01",
  recoverable_value: "95000",
  hypothetical_book_value: "90000",
  carrying_amount_before: "80000",
  reversal_amount: "15000",
  carrying_amount_after: "95000",
  is_capped: false,
};
const postedReversal = { ...draftReversal, id: 22, status: "POSTED", reversal_journal_number: "JE-77" };

describe("AssetsPage — تأكيد عكس الاضمحلال", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/assets/assets/")) return Promise.resolve([asset]);
      if (path.includes("/assets/impairment-reversals/")) {
        return Promise.resolve([draftReversal, postedReversal]);
      }
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({});
    vi.spyOn(window, "confirm").mockReset();
  });

  const openAsset = async () => {
    render(
      <MemoryRouter initialEntries={["/assets/register"]}>
        <AssetsPage />
      </MemoryRouter>,
    );
    // زر «التفاصيل» انتقل لقائمة «…» في صف الأصل (RowActions menuOnly)
    // بعد ما الزرّين الظاهرين بقوا يخرجوا الجدول عن الحاوية عند 1024.
    fireEvent.click((await screen.findAllByTitle("إجراءات أخرى"))[0]);
    // حارس صارم: «التفاصيل» لازم تبقى واحدة جوه القائمة المفتوحة. البحث
    // محصور في القائمة (role="menu") لأن الصفحة فيها أزرار «التفاصيل» تانية
    // في جداول/صفوف تانية — والتكرار جوه القائمة نفسه بيفضل يفشّل التست.
    const menu = await screen.findByRole("menu");
    fireEvent.click(within(menu).getByRole("button", { name: "التفاصيل" }));
    return screen.findByRole("button", { name: "ترحيل" });
  };

  it("لا ترحّل عكس الاضمحلال عند إلغاء التأكيد، والرسالة تذكر الأصل والمبلغ", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    const button = await openAsset();
    fireEvent.click(button);
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("FA-7");
    expect(message).toContain("15,000.00");
  }, 30000);

  it("ترحّل بعد التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    const button = await openAsset();
    fireEvent.click(button);
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/assets/impairment-reversals/21/post/"),
    );
  }, 30000);

  it("لا تلغي العكس عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    await openAsset();
    fireEvent.click(screen.getByRole("button", { name: "إلغاء العكس" }));
    expect(apiPostNoBody).not.toHaveBeenCalled();
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("FA-7");
    expect(message).toContain("15,000.00");
  }, 30000);
});
