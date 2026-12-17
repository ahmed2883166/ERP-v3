// شاشة المطالبات: سداد المطالبة للشركة المشحون له (٢١٢٠) — الزر والمسار الصحيح.
// الالتزام لا يُقفل قبل خصم المطالبة من صاحب العربية، فالشاشة لا تعرض
// السداد إلا بعد خصم فعلي، وتعرض عكس السداد حين يوجد سداد قائم.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
const permissions = { current: ["logistics:approve", "logistics:reverse"] as string[] };
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: permissions.current,
    loading: false,
    hasPerm: (code: string) => permissions.current.includes(code),
  }),
}));

import { apiGet, apiPost } from "../../api";
import { ClaimsPage } from "../logistics";

const baseClaim = {
  id: 4,
  waybill: 11,
  waybill_number: "WB-0011",
  shipper: 7,
  shipper_name: "شركة الشحن الأولى",
  owner: 2,
  owner_name: "صاحب العربية أحمد",
  kind: "SHORTAGE",
  kind_display: "عجز حمولة",
  amount: 5000,
  amount_applied: 5000,
  remaining: 0,
  reason: "عجز موثق",
  deduction_source: "SETTLEMENT",
  destination: "SHIPPER",
  status: "SETTLED",
  status_display: "مخصومة بالكامل",
  claim_date: "2026-12-08",
  shipper_settlement: null,
};

const lists: Record<string, unknown> = {};

const renderPage = () => {
  (apiGet as unknown as ReturnType<typeof vi.fn>).mockImplementation((url: string) => {
    const key = Object.keys(lists).find((k) => url.startsWith(k));
    return Promise.resolve(key ? lists[key] : []);
  });
  render(
    <MemoryRouter>
      <ClaimsPage />
    </MemoryRouter>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  permissions.current = ["logistics:approve", "logistics:reverse"];
  Object.keys(lists).forEach((k) => delete lists[k]);
  lists["/logistics/claims/"] = [baseClaim];
  lists["/treasury/accounts/"] = [{ id: 3, name: "الصندوق الرئيسي" }];
  lists["/retail/invoices/"] = [{ id: 9, number: "SI-0009", total: "10000.00" }];
  (apiPost as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({});
});

describe("سداد المطالبة للشركة المشحون له", () => {
  it("يعرض الزر بعد الخصم ويُرسل مبلغ المخصوم من الخزينة", async () => {
    renderPage();
    const button = await screen.findByText("سداد للمشحون له");
    fireEvent.click(button);
    // السداد النقدي يحتاج حساب خزينة صريحًا.
    fireEvent.change(await screen.findByLabelText(/حساب الخزينة/), { target: { value: "3" } });
    fireEvent.click(await screen.findByText("تأكيد السداد"));
    await waitFor(() => expect(apiPost).toHaveBeenCalled());
    const [url, payload] = (apiPost as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(url).toBe("/logistics/claims/4/settle/");
    expect(payload.method).toBe("TREASURY");
    expect(payload.amount).toBe("5000");
    expect(payload.treasury_account).toBe(3);
  });

  it("لا يعرض السداد قبل خصم المطالبة من صاحب العربية", async () => {
    lists["/logistics/claims/"] = [{ ...baseClaim, amount_applied: 0, status: "APPROVED", status_display: "معتمدة" }];
    renderPage();
    await screen.findByText("WB-0011");
    expect(screen.queryByText("سداد للمشحون له")).toBeNull();
  });

  it("يعرض عكس السداد للمطالبة المسدَّدة ويرسل طلب العكس", async () => {
    lists["/logistics/claims/"] = [
      {
        ...baseClaim,
        shipper_settlement: { id: 8, method: "TREASURY", method_display: "صرف من الخزينة", amount: "5000.00", write_off: "0.00", settlement_date: "2026-12-15", sales_invoice: null },
      },
    ];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderPage();
    const button = await screen.findByText("عكس السداد");
    expect(screen.queryByText("سداد للمشحون له")).toBeNull();
    fireEvent.click(button);
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/logistics/claims/4/reverse-settlement/", {}));
  });

  it("لا يعرض أزرار السداد بلا صلاحية الاعتماد", async () => {
    permissions.current = ["logistics:reverse"];
    renderPage();
    await screen.findByText("WB-0011");
    expect(screen.queryByText("سداد للمشحون له")).toBeNull();
  });
  it("يعرض سداد الباقي بعد سداد سابق ويحدد السداد عند عكسه", async () => {
    const first = { id: 8, amount: "3000.00", settlement_date: "2026-12-15" };
    lists["/logistics/claims/"] = [{
      ...baseClaim,
      shipper_settlement: first,
      shipper_settlements: [first],
      shipper_remaining: "2000.00",
    }];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "سداد للمشحون له" }));
    expect((screen.getByLabelText("المبلغ") as HTMLInputElement).value).toBe("2000.00");
    fireEvent.click(await screen.findByRole("button", { name: "عكس السداد" }));
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith("/logistics/claims/4/reverse-settlement/", { settlement: 8 }));
  });
});
