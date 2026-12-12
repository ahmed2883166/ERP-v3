// S4-05 / S4-06 / S4-09: تأكيد إجراءات عقود الخدمات، تأكيد إنشاء الفاتورة
// مع إظهار الإجمالي، وحماية من الضغط المزدوج.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() };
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

import { apiGet, apiPost, fmtMoney } from "../../api";
import { ServiceContractsPage, ServiceOrdersPage } from "../services/index";

const contract = {
  id: 1,
  customer: 2,
  customer_name: "عميل الخدمة",
  branch: 1,
  branch_name: "الفرع الرئيسي",
  title: "عقد صيانة سنوي",
  service_type: "صيانة",
  category: "دوري",
  description: "",
  start_date: "2026-12-01",
  end_date: "2027-11-30",
  billing_mode: "MONTHLY",
  billing_mode_display: "شهري",
  price: "12000",
  hourly_rate: "0",
  tax_rate: "14",
  billing_day: 1,
  status: "DRAFT",
  status_display: "مسودة",
  open_orders_count: 0,
  cycles_count: 0,
  notes: "",
};

const order = {
  id: 5,
  branch: 1,
  branch_name: "الفرع الرئيسي",
  contract: null,
  contract_title: "",
  contract_billing_mode: "ONE_OFF",
  customer: 2,
  customer_name: "عميل الخدمة",
  technician: null,
  technician_name: "",
  title: "تركيب",
  description: "",
  status: "DONE",
  status_display: "منفذ",
  priority: "NORMAL",
  priority_display: "عادي",
  amount: "0",
  hourly_rate: "0",
  tax_rate: "0",
  scheduled_date: "2026-12-01",
  checklist: [],
  actual_hours: "2",
  completion_notes: "",
  completed_at: "2026-12-02",
  sales_invoice: null,
  billing_cycle: null,
  billed_amount: "0",
  materials: [],
  materials_cost: "0",
  materials_charge: "0",
  service_charge: "1000",
  billable_amount: "2500",
};

describe("ServiceContractsPage — تأكيد إجراءات العقد", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/services/contracts/")) return Promise.resolve([contract]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ ...contract, status: "ACTIVE" });
    vi.spyOn(window, "confirm").mockReset();
  });

  it("لا تفعّل العقد عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/services/contracts"]}>
        <ServiceContractsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "تفعيل" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تفعّل العقد بعد التأكيد مرة واحدة فقط عند الضغط المزدوج", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    let resolvePost: () => void = () => {};
    vi.mocked(apiPost).mockImplementation(
      () =>
        new Promise<never>((resolve) => {
          resolvePost = () => resolve(undefined as never);
        }),
    );
    render(
      <MemoryRouter initialEntries={["/services/contracts"]}>
        <ServiceContractsPage />
      </MemoryRouter>,
    );
    const button = await screen.findByRole("button", { name: "تفعيل" });
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.click(button);
    expect(apiPost).toHaveBeenCalledTimes(1);
    resolvePost();
  }, 30000);
});

describe("ServiceOrdersPage — تأكيد إنشاء الفاتورة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/services/orders/")) return Promise.resolve([order]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPost).mockReset();
    vi.mocked(apiPost).mockResolvedValue({ number: "INV-77", total: "2500" });
    vi.spyOn(window, "confirm").mockReset();
  });

  const selectOrder = async () => {
    render(
      <MemoryRouter initialEntries={["/services/orders"]}>
        <ServiceOrdersPage />
      </MemoryRouter>,
    );
    const checkbox = await screen.findByRole("checkbox");
    fireEvent.click(checkbox);
    return screen.findByRole("button", { name: /إنشاء فاتورة مسودة/ });
  };

  it("لا تنشئ الفاتورة عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    const button = await selectOrder();
    fireEvent.click(button);
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPost).not.toHaveBeenCalled();
  }, 30000);

  it("تنشئ الفاتورة بعد التأكيد ورسالة التأكيد تذكر الإجمالي", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    const button = await selectOrder();
    fireEvent.click(button);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith("/services/orders/create-invoice/", expect.any(Object)),
    );
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    // المعيار الموحّد: fmtMoney (أرقام لاتينية + فاصلة آلاف + خانتان عشريتان)
    const total = fmtMoney(2500);
    expect(message).toContain(total);
    expect(message).toContain("1");
  }, 30000);
});
