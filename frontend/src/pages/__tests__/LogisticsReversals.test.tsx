import { describe, expect, it, vi, beforeEach } from "vitest";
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
    apiUploadForm: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
const permissions = { current: [] as string[] };
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: permissions.current,
    loading: false,
    hasPerm: (code: string) => permissions.current.includes(code),
  }),
}));

import { apiGet, apiPost } from "../../api";
import { ClaimsPage, OwnerSettlementsPage } from "../logistics";

const claim = (over: Record<string, unknown> = {}) => ({
  id: 4,
  waybill: 11,
  waybill_number: "WB-0011",
  shipper_name: "شركة تجريبية للعرض",
  owner: 2,
  owner_name: "صاحب العربية أحمد",
  kind: "SHORTAGE",
  kind_display: "عجز حمولة",
  amount: 1500,
  amount_applied: 0,
  remaining: 1500,
  reason: "عجز ٣٠ كجم",
  deduction_source: "SETTLEMENT",
  destination: "SHIPPER",
  status: "APPROVED",
  status_display: "معتمدة",
  claim_date: "2026-12-08",
  ...over,
});

const custody = {
  id: 3,
  driver: 5,
  driver_name: "سائق محمود",
  owner: 2,
  owner_name: "صاحب العربية أحمد",
  waybill: null,
  waybill_number: "",
  amount: 2000,
  amount_recovered: 0,
  remaining: 2000,
  custody_date: "2026-12-07",
  status: "OPEN",
  status_display: "مفتوحة",
};

const advance = {
  id: 9,
  owner: 2,
  owner_name: "صاحب العربية أحمد",
  amount: 1000,
  amount_recovered: 0,
  remaining: 1000,
  advance_date: "2026-12-06",
  status: "REVERSED",
  status_display: "معكوسة",
};

function mockGet(claims: unknown[] = [claim()]) {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.includes("/logistics/claims/")) return Promise.resolve(claims);
    if (path.includes("/logistics/driver-custodies/")) return Promise.resolve([custody]);
    if (path.includes("/logistics/owner-advances/")) return Promise.resolve([advance]);
    if (path.includes("/logistics/waybills/")) return Promise.resolve([]);
    if (path.includes("/logistics/owner-settlements/")) return Promise.resolve([]);
    if (path.includes("/logistics/reports/")) return Promise.resolve({ owner_balances: [] });
    if (path.includes("/logistics/vehicles/")) return Promise.resolve([]);
    if (path.includes("/logistics/drivers/")) return Promise.resolve([]);
    if (path.includes("/partners/suppliers/"))
      return Promise.resolve([{ id: 2, name: "صاحب العربية أحمد" }]);
    if (path.includes("/partners/customers/")) return Promise.resolve([]);
    if (path.includes("/core/branches/")) return Promise.resolve([{ id: 1, name: "الرئيسي" }]);
    if (path.includes("/hr/employees/")) return Promise.resolve([]);
    if (path.includes("/treasury/accounts/"))
      return Promise.resolve([{ id: 1, name: "الخزينة", kind: "CASH" }]);
    return Promise.reject(new Error(`unexpected ${path}`));
  });
}

async function renderClaims(claims: unknown[] = [claim()]) {
  mockGet(claims);
  render(
    <MemoryRouter>
      <ClaimsPage />
    </MemoryRouter>,
  );
  await waitFor(() => expect(screen.getByText("WB-0011")).toBeInTheDocument());
}

describe("عكس مستندات النقل — المطالبات", { timeout: 60000 }, () => {
  beforeEach(() => {
    vi.clearAllMocks();
    permissions.current = ["logistics:reverse"];
    vi.mocked(apiPost).mockResolvedValue(claim({ status: "REVERSED" }));
  });

  it("المطالبة المعتمدة تعرض «عكس»، والتأكيد يذكر ما سيُعكس ويستدعي الإجراء", async () => {
    await renderClaims();
    fireEvent.click(screen.getByRole("button", { name: "عكس" }));

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("عكس المطالبة")).toBeInTheDocument();
    expect(within(dialog).getByText(/عجز حمولة/)).toBeInTheDocument();
    expect(within(dialog).getByText(/WB-0011/)).toBeInTheDocument();
    expect(within(dialog).getByText(/إن سبق خصمها في تسوية فسيُرفض العكس/)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "تأكيد عكس المطالبة" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/logistics/claims/4/reverse/", {}),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("رسالة رفض الخلفية تظهر كما هي وتبقى النافذة مفتوحة", async () => {
    vi.mocked(apiPost).mockRejectedValue(
      new Error("المطالبة مخصومة في التسوية SET-0009 — اعكس التسوية أولًا ثم اعكسها."),
    );
    await renderClaims();
    fireEvent.click(screen.getByRole("button", { name: "عكس" }));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "تأكيد عكس المطالبة" }),
    );
    await waitFor(() =>
      expect(
        within(screen.getByRole("dialog")).getByText(
          "المطالبة مخصومة في التسوية SET-0009 — اعكس التسوية أولًا ثم اعكسها.",
        ),
      ).toBeInTheDocument(),
    );
  });

  it("المطالبة المعكوسة أو المسودة بلا زر عكس", async () => {
    await renderClaims([claim({ id: 5, status: "REVERSED", status_display: "معكوسة" }), claim({ id: 6, waybill_number: "WB-0012", status: "DRAFT", status_display: "مسودة" })]);
    expect(screen.queryByRole("button", { name: "عكس" })).toBeNull();
  });

  it("المطالبة المخصومة في تسوية تُعرض بزر معطّل", async () => {
    await renderClaims([claim({ id: 8, amount_applied: 900, status: "PARTIAL", status_display: "مخصومة جزئيًا" })]);
    const button = screen.getByRole("button", { name: "عكس" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "سبقت خصمها في تسوية — اعكس التسوية أولًا");
  });

  it("بدون صلاحية logistics:reverse لا يظهر الزر", async () => {
    permissions.current = [];
    await renderClaims();
    expect(screen.queryByRole("button", { name: "عكس" })).toBeNull();
  });
});

describe("عكس مستندات النقل — عهد السائقين والدفعات", { timeout: 60000 }, () => {
  beforeEach(() => {
    vi.clearAllMocks();
    permissions.current = ["logistics:reverse"];
    vi.mocked(apiPost).mockResolvedValue({ ...custody, status: "REVERSED" });
  });

  it("عهدة السائق تُعكس من صفحة التسويات بنافذة تأكيد", async () => {
    mockGet();
    render(
      <MemoryRouter>
        <OwnerSettlementsPage />
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(screen.getByRole("option", { name: "صاحب العربية أحمد" })).toBeInTheDocument(),
    );
    fireEvent.change(screen.getByLabelText(/^صاحب العربية/), { target: { value: "2" } });
    await waitFor(() => expect(screen.getByText("سائق محمود")).toBeInTheDocument());

    // الدفعة المقدمة في هذا العرض معكوسة، فالزر الوحيد الظاهر هو زر العهدة.
    fireEvent.click(screen.getByRole("button", { name: "عكس" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("عكس عهدة سائق")).toBeInTheDocument();
    expect(within(dialog).getByText(/سائق محمود/)).toBeInTheDocument();
    expect(within(dialog).getByText(/يعود رصيد الخزينة كما كان/)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "تأكيد عكس العهدة" }));
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/logistics/driver-custodies/3/reverse/", {}),
    );
  });
});


describe("Logistics claim permission gates", () => {
  it("does not tie approval or rejection of a draft to permission to create claims", async () => {
    mockGet([claim({ status: "DRAFT", status_display: "مسودة" })]);
    permissions.current = ["logistics:view", "logistics:approve"];
    render(<MemoryRouter><ClaimsPage /></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "اعتماد" })).toBeVisible();
    expect(screen.getByRole("button", { name: "رفض" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "إنشاء مطالبة" })).not.toBeInTheDocument();
  });

  it("does not expose draft approval or rejection to a claim creator without approval rights", async () => {
    mockGet([claim({ status: "DRAFT", status_display: "مسودة" })]);
    permissions.current = ["logistics:view", "logistics:create"];
    render(<MemoryRouter><ClaimsPage /></MemoryRouter>);
    expect(await screen.findByText("WB-0011")).toBeVisible();
    expect(screen.getByRole("button", { name: "إنشاء مطالبة" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "اعتماد" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "رفض" })).not.toBeInTheDocument();
  });
});
