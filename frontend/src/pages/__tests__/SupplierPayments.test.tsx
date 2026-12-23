import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import SupplierPaymentsPage from "../SupplierPayments";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPostNoBody: vi.fn(),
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
    permissions: [],
    loading: false,
    hasPerm: () => true,
  }),
}));

import { apiGet, apiPostNoBody } from "../../api";

const posted = {
  id: 7,
  number: "PAY-7",
  payment_date: "2026-12-01",
  amount: 500,
  supplier_name: "مورد اختبار",
  treasury_name: "الخزينة",
  status: "POSTED",
  reversal_entry: null,
  allocations: [],
};
const reversed = { ...posted, id: 8, number: "PAY-8", status: "REVERSED", reversal_entry: 99 };

describe("SupplierPaymentsPage — عكس الدفعة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/purchasing/payments/")) return Promise.resolve([posted, reversed]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockResolvedValue({ ...posted, status: "REVERSED" });
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("يعرض الحالة وزر العكس للمرحّلة فقط ويستدعي نقطة العكس بعد التأكيد", async () => {
    render(
      <MemoryRouter initialEntries={["/purchasing/payments"]}>
        <SupplierPaymentsPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText("PAY-7")).toBeTruthy();
    expect(screen.getByText("مرحّلة")).toBeTruthy();
    expect(screen.getByText("معكوسة")).toBeTruthy();

    // الإجراءات بقت جوه قائمة «…» لكل صف (معيار #707: زر إجراءات واحد
    // بدل عمود أزرار)، فالزر موجود لكن بيتفتح الأول.
    fireEvent.click(screen.getAllByTitle("إجراءات أخرى")[0]);
    // الإجراءات بقت جوه قائمة «…» لكل صف (معيار #707: زر إجراءات واحد
    // بدل عمود أزرار)، فالزر موجود لكن بيتفتح الأول.
    fireEvent.click(screen.getAllByTitle("إجراءات أخرى")[0]);
    const buttons = screen.getAllByRole("button", { name: "عكس" });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);

    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/purchasing/payments/7/reverse/"),
    );
    expect(window.confirm).toHaveBeenCalled();
  }, 30000);

  it("لا يعكس عند إلغاء التأكيد", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    render(
      <MemoryRouter initialEntries={["/purchasing/payments"]}>
        <SupplierPaymentsPage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getAllByTitle("إجراءات أخرى")[0]);
    fireEvent.click(screen.getAllByTitle("إجراءات أخرى")[0]);
    const button = await screen.findByRole("button", { name: "عكس" });
    fireEvent.click(button);
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);
});

// S2-09: ترحيل دفعة المورد يحتاج تأكيدًا صريحًا (كالمرآة للعكس).
const draftPayment = {
  id: 9,
  number: "PAY-9",
  payment_date: "2026-12-02",
  amount: 1200,
  supplier_name: "مورد الترحيل",
  treasury_name: "خزينة المدفوعات",
  status: "DRAFT",
  reversal_entry: null,
  allocations: [],
};

describe("SupplierPaymentsPage — تأكيد ترحيل الدفعة", () => {
  beforeEach(() => {
    vi.mocked(apiGet).mockImplementation((path: string) => {
      if (path.includes("/purchasing/payments/")) return Promise.resolve([draftPayment]);
      return Promise.resolve([]);
    });
    vi.mocked(apiPostNoBody).mockReset();
    vi.mocked(apiPostNoBody).mockResolvedValue({ ...draftPayment, status: "POSTED" });
    vi.spyOn(window, "confirm").mockReturnValue(false);
  });

  it("لا ترحّل عند إلغاء التأكيد", async () => {
    render(
      <MemoryRouter initialEntries={["/purchasing/payments"]}>
        <SupplierPaymentsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    expect(window.confirm).toHaveBeenCalled();
    expect(apiPostNoBody).not.toHaveBeenCalled();
  }, 30000);

  it("ترحّل بعد التأكيد ورسالة التأكيد تذكر المبلغ والمورد", async () => {
    vi.mocked(window.confirm).mockReturnValue(true);
    render(
      <MemoryRouter initialEntries={["/purchasing/payments"]}>
        <SupplierPaymentsPage />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "ترحيل" }));
    await waitFor(() =>
      expect(apiPostNoBody).toHaveBeenCalledWith("/purchasing/payments/9/post/"),
    );
    const message = vi.mocked(window.confirm).mock.calls[0][0] as string;
    expect(message).toContain("PAY-9");
    expect(message).toContain("1,200.00");
    expect(message).toContain("مورد الترحيل");
  }, 30000);
});
