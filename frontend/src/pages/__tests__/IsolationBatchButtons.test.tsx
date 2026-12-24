// 5/5 (تقرير 16 ديسمبر): أزرار الإلغاء/الإرسال كانت تنفذ بضغطة واحدة بلا
// بوابة صلاحية ولا تأكيد. كل اختبار هنا يثبت بندًا من التقرير بسيناريوهين:
//   (أ) بصلاحية الخادم الفعلية فقط → الزر ظاهر، والضغط يطلب تأكيدًا ولا
//       يرسل الطلب إن أُلغي التأكيد.
//   (ب) بصلاحية قريبة لكن ليست التي يشترطها الخادم → الزر غير ظاهر أصلًا،
//       فلا يأخذ المستخدم 403 بعد ضغطة.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

// مجموعة الصلاحيات التي يراها الخطاف — تُضبط في كل اختبار قبل الرسم.
const { perms } = vi.hoisted(() => ({ perms: new Set<string>() }));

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
  usePermissions: () => ({
    roles: [],
    permissions: [...perms],
    loading: false,
    hasPerm: (code: string) => perms.has(code),
  }),
}));

import { apiGet, apiPost, apiPostNoBody } from "../../api";
import DeliveryNotesPage from "../DeliveryNotes";
import RFQsPage from "../RFQs";
import StockCountsPage from "../StockCounts";
import RequisitionsPage from "../procurement/Requisitions";
import ServiceAcceptancesPage from "../procurement/ServiceAcceptances";
import { ClaimsPage, OwnerSettlementsPage } from "../logistics/index";

const note = {
  id: 9,
  number: "DN-1",
  status: "DRAFT",
  delivery_date: "2026-12-10",
  sales_order: 1,
  sales_order_number: "SO-1",
  branch: 1,
  lines: [],
};
const rfq = {
  id: 3,
  number: "RFQ-1",
  title: "طلب عرض سعر",
  status: "DRAFT",
  rfq_date: "2026-12-10",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  lines: [],
  quotes_count: 0,
};
const countSession = {
  id: 4,
  number: "SC-1",
  status: "DRAFT",
  count_date: "2026-12-10",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  lines: [],
};
const requisition = {
  id: 5,
  number: "PR-1",
  status: "DRAFT",
  requisition_date: "2026-12-10",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  department: "التشغيل",
  purpose: "قطع غيار",
  requester_name: "أحمد",
  lines: [],
};
const acceptance = {
  id: 6,
  number: "SA-1",
  status: "DRAFT",
  acceptance_date: "2026-12-10",
  branch: 1,
  supplier_name: "مورد الخدمة",
  received_by_name: "أحمد",
  lines: [],
};

const settlement = {
  id: 7,
  number: "OS-1",
  status: "POSTED",
  owner_name: "صاحب العربية",
  gross_entitlement: "10000",
  commission_total: "500",
  withholding_total: "0",
  custody_total: "0",
  claims_total: "0",
  advances_total: "0",
  net_paid: "9500",
};
const claim = {
  id: 8,
  waybill_number: "WB-1",
  shipper_name: "الشركة المشحون لها",
  owner_name: "صاحب العربية",
  kind_display: "عجز حمولة",
  amount: "1500",
  amount_applied: "0",
  remaining: "1500",
  status: "DRAFT",
  status_display: "مسودة",
  deduction_source: "SETTLEMENT",
};

const rowsFor = (path: string) => {
  if (path.includes("/retail/delivery-notes/")) return [note];
  if (path.includes("/purchasing/rfqs/")) return [rfq];
  if (path.includes("/retail/stock-counts/")) return [countSession];
  if (path.includes("requisitions")) return [requisition];
  if (path.includes("service-acceptances")) return [acceptance];
  if (path.includes("/logistics/owner-settlements/")) return [settlement];
  if (path.includes("/logistics/claims/")) return [claim];
  return [];
};

const renderAt = (path: string, ui: React.ReactElement) =>
  render(<MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>);

beforeEach(() => {
  perms.clear();
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiGet).mockImplementation((path: string) => Promise.resolve(rowsFor(path)) as never);
  vi.mocked(apiPostNoBody).mockReset();
  vi.mocked(apiPostNoBody).mockResolvedValue({} as never);
  vi.spyOn(window, "confirm").mockReset();
});

describe("٥/٥ — إذن التسليم", () => {
  it("لا يعرض «إلغاء» لمن يملك retail:post بلا retail:edit (الخادم يشترط edit)", async () => {
    perms.add("retail:view");
    perms.add("retail:post");
    renderAt("/retail/delivery-notes", <DeliveryNotesPage />);
    await screen.findByText("DN-1");
    expect(screen.getByRole("button", { name: "ترحيل" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "إلغاء" })).toBeNull();
  });

  it("يطلب تأكيدًا قبل الإلغاء ولا يرسل عند الرفض", async () => {
    perms.add("retail:view");
    perms.add("retail:edit");
    vi.mocked(window.confirm).mockReturnValue(false);
    renderAt("/retail/delivery-notes", <DeliveryNotesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  });

  it("يرسل إلغاء الإذن بعد التأكيد", async () => {
    perms.add("retail:view");
    perms.add("retail:edit");
    vi.mocked(window.confirm).mockReturnValue(true);
    renderAt("/retail/delivery-notes", <DeliveryNotesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    await screen.findByText("DN-1");
    expect(apiPostNoBody).toHaveBeenCalledWith("/retail/delivery-notes/9/cancel/");
  });
});

describe("٥/٥ — طلب عرض السعر (RFQ)", () => {
  it("إلغاء RFQ يحتاج purchasing:approve كما يشترط الخادم، لا edit", async () => {
    perms.add("purchasing:view");
    perms.add("purchasing:edit");
    renderAt("/purchasing/rfqs", <RFQsPage />);
    await screen.findByText("RFQ-1");
    // الإجراءات الثانوية جوه منيو «⋯» (نمط الجداول).
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    expect(screen.getByRole("button", { name: "إرسال للموردين" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "إلغاء" })).toBeNull();
  });

  it("يعرض الإرسال لصاحب purchasing:edit ويطلب تأكيدًا", async () => {
    perms.add("purchasing:view");
    perms.add("purchasing:edit");
    vi.mocked(window.confirm).mockReturnValue(false);
    renderAt("/purchasing/rfqs", <RFQsPage />);
    fireEvent.click(await screen.findByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "إرسال للموردين" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  });

  it("يعرض الإلغاء لصاحب purchasing:approve", async () => {
    perms.add("purchasing:view");
    perms.add("purchasing:approve");
    renderAt("/purchasing/rfqs", <RFQsPage />);
    await screen.findByText("RFQ-1");
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    expect(screen.getByRole("button", { name: "إلغاء" })).toBeTruthy();
    // وبلا purchasing:edit لا يظهر الإرسال.
    expect(screen.queryByRole("button", { name: "إرسال للموردين" })).toBeNull();
  });
});

describe("٥/٥ — جلسة الجرد", () => {
  it("لا يعرض «إلغاء» لمن يملك retail:post/approve بلا edit", async () => {
    perms.add("retail:view");
    perms.add("retail:post");
    perms.add("retail:approve");
    renderAt("/retail/stock-counts", <StockCountsPage />);
    await screen.findByText("SC-1");
    expect(screen.queryByRole("button", { name: "إلغاء" })).toBeNull();
  });

  it("يطلب تأكيدًا قبل إلغاء الجرد", async () => {
    perms.add("retail:view");
    perms.add("retail:edit");
    vi.mocked(window.confirm).mockReturnValue(false);
    renderAt("/retail/stock-counts", <StockCountsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  });
});

describe("٥/٥ — طلب الشراء الداخلي", () => {
  it("لا يعرض «إلغاء» لصاحب procurement:approve وحده (الخادم يشترط edit)", async () => {
    perms.add("procurement:view");
    perms.add("procurement:approve");
    renderAt("/procurement/requisitions", <RequisitionsPage />);
    await screen.findByText("PR-1");
    expect(screen.queryByRole("button", { name: "إلغاء" })).toBeNull();
  });

  it("يعرض الإلغاء لصاحب procurement:edit ويطلب تأكيدًا", async () => {
    perms.add("procurement:view");
    perms.add("procurement:edit");
    vi.mocked(window.confirm).mockReturnValue(false);
    renderAt("/procurement/requisitions", <RequisitionsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  });
});

describe("٥/٥ — استلام الخدمات", () => {
  it("لا يعرض «إلغاء» لصاحب procurement:approve وحده", async () => {
    perms.add("procurement:view");
    perms.add("procurement:approve");
    renderAt("/procurement/service-acceptances", <ServiceAcceptancesPage />);
    await screen.findByText("SA-1");
    expect(screen.queryByRole("button", { name: "إلغاء" })).toBeNull();
  });

  it("يعرض الإلغاء لصاحب procurement:edit ويطلب تأكيدًا", async () => {
    perms.add("procurement:view");
    perms.add("procurement:edit");
    vi.mocked(window.confirm).mockReturnValue(false);
    renderAt("/procurement/service-acceptances", <ServiceAcceptancesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  });
});

describe("٥/٥ — عكس تسوية صاحب العربية", () => {
  it("لا يعرض «عكس» لمن يملك logistics:post بلا logistics:reverse", async () => {
    perms.add("logistics:view");
    perms.add("logistics:post");
    renderAt("/logistics/owner-settlements", <OwnerSettlementsPage />);
    await screen.findByText("OS-1");
    expect(screen.queryByRole("button", { name: "عكس" })).toBeNull();
  });

  it("يطلب تأكيدًا قبل العكس ولا يرسل عند الرفض", async () => {
    perms.add("logistics:view");
    perms.add("logistics:reverse");
    vi.mocked(window.confirm).mockReturnValue(false);
    renderAt("/logistics/owner-settlements", <OwnerSettlementsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "عكس" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("يعكس التسوية بعد التأكيد", async () => {
    perms.add("logistics:view");
    perms.add("logistics:reverse");
    vi.mocked(window.confirm).mockReturnValue(true);
    renderAt("/logistics/owner-settlements", <OwnerSettlementsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "عكس" }));
    await screen.findByText("OS-1");
    expect(apiPost).toHaveBeenCalledWith("/logistics/owner-settlements/7/reverse/", {});
  });
});

describe("٥/٥ — رفض مطالبة صاحب العربية", () => {
  it("يطلب تأكيدًا قبل الرفض ولا يرسل عند الرفض", async () => {
    perms.add("logistics:view");
    perms.add("logistics:approve");
    vi.mocked(window.confirm).mockReturnValue(false);
    renderAt("/logistics/claims", <ClaimsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "رفض" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("لا يعرض «رفض» لمن يملك logistics:view وحدها", async () => {
    perms.add("logistics:view");
    renderAt("/logistics/claims", <ClaimsPage />);
    await screen.findByText("WB-1");
    expect(screen.queryByRole("button", { name: "رفض" })).toBeNull();
  });
});
