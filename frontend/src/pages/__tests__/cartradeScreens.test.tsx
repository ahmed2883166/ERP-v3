// شاشات تجارة العربيات: تُرسم بلا أخطاء، وتقرأ من مسارات الموديول، وترسل
// الطلبات الصحيحة (إضافة عربية · استلام شراء · بيع · ترحيل مصروف).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
    apiDelete: vi.fn(),
    apiPostNoBody: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

// الشاشات بقت محروسة بصلاحيات (بند ٤١): الاختبار يمثل مديرًا بكل الصلاحيات،
// وحالة «مشاهدة فقط» لها ملف تست مستقل.
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: ["admin"],
    permissions: ["cartrade:view", "cartrade:create", "cartrade:edit"],
    loading: false,
    hasPerm: () => true,
    hasCompanyPerm: () => true,
  }),
}));

import { apiGet, apiPost } from "../../api";
import {
  CartradeExpensesPage,
  CartradeProfitabilityPage,
  CartradeReservationsPage,
  CartradeVehiclesPage,
} from "../cartrade";

const get = apiGet as unknown as ReturnType<typeof vi.fn>;
const post = apiPost as unknown as ReturnType<typeof vi.fn>;

function route(path: string): unknown {
  if (path.startsWith("/cartrade/vehicles/profitability")) {
    return [{ chassis_number: "CH-1", total_cost: "100000", sale_price: "130000", profit: "30000" }];
  }
  if (path.startsWith("/cartrade/vehicles")) {
    return [
      {
        id: 1,
        chassis_number: "CH-1",
        make: "مان",
        model_name: "TGS",
        status: "AVAILABLE",
        total_cost: "100000",
        sale_price_asked: "130000",
      },
    ];
  }
  if (path.startsWith("/cartrade/expenses")) {
    return [
      {
        id: 7,
        display_number: "VEH-EXP-1",
        vehicle: 1,
        kind: "TRANSPORT",
        amount: "5000",
        expense_date: "2026-12-01",
        status: "DRAFT",
      },
    ];
  }
  if (path.startsWith("/cartrade/reservations")) {
    return [
      {
        id: 3,
        display_number: "RES-1",
        vehicle: 1,
        customer: 2,
        deposit_amount: "10000",
        reserved_until: "2026-12-31",
        status: "ACTIVE",
      },
    ];
  }
  if (path.startsWith("/core/branches")) return [{ id: 5, name_ar: "الفرع الرئيسي" }];
  if (path.startsWith("/retail/products")) return [{ id: 11, name: "شاحنة", tracking_mode: "SERIAL" }];
  if (path.startsWith("/partners/customers")) return [{ id: 2, name: "عميل" }];
  if (path.startsWith("/partners/suppliers")) return [{ id: 4, name: "مورد" }];
  if (path.startsWith("/treasury/accounts")) return [{ id: 9, name_ar: "خزينة" }];
  return [];
}

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  get.mockImplementation((path: string) => Promise.resolve(route(path)));
  post.mockResolvedValue({});
});

/** عربية واحدة بالحالة المطلوبة — لإجراءات صف العربية. */
function mockVehicles(status: "AVAILABLE" | "RESERVED") {
  get.mockImplementation((path: string) =>
    Promise.resolve(
      path.startsWith("/cartrade/vehicles") && !path.includes("profitability")
        ? [
            {
              id: 1,
              chassis_number: "CH-1",
              make: "مان",
              model_name: "TGS",
              status,
              total_cost: "100000",
              sale_price_asked: "130000",
              active_reservation:
                status === "RESERVED"
                  ? { id: 9, display_number: "RES-9", customer_name: "عميل" }
                  : null,
            },
          ]
        : route(path),
    ),
  );
}

describe("cartrade screens", () => {
  it("lists vehicles and creates one", async () => {
    render(
      <MemoryRouter>
        <CartradeVehiclesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("CH-1")).toBeTruthy());

    fireEvent.change(screen.getByLabelText("الفرع"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("صنف العربية (متتبع بالسيريال)"), { target: { value: "11" } });
    fireEvent.change(screen.getByLabelText("رقم الشاسيه/السيريال"), { target: { value: "CH-9" } });
    fireEvent.change(screen.getByLabelText("الماركة"), { target: { value: "فولفو" } });
    fireEvent.click(screen.getByRole("button", { name: "إضافة العربية" }));

    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/cartrade/vehicles/", expect.objectContaining({ chassis_number: "CH-9" })),
    );
  });

  it("posts a draft expense", async () => {
    render(
      <MemoryRouter>
        <CartradeExpensesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("VEH-EXP-1")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "ترحيل" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cartrade/expenses/7/post/", {}));
  });

  it("cancels an active reservation", async () => {
    render(
      <MemoryRouter>
        <CartradeReservationsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("RES-1")).toBeTruthy());
    // «إلغاء» إجراء ثانوي داخل قائمة الصف، و«تحويل لبيع» هو الأساسي.
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cartrade/reservations/3/cancel/", {}));
  });

  it("shows the reservation deposit in the list without expanding the row", async () => {
    // ب29: حجز VRES بعربون 50,000 كان يظهر برقمه وعميله وحالته فقط، والعربون
    // داخل «التفاصيل». القائمة نفسها يجب أن تحمل القيمة.
    render(
      <MemoryRouter>
        <CartradeReservationsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("RES-1")).toBeTruthy());
    expect(screen.getByRole("columnheader", { name: "العربون" })).toBeTruthy();
    expect(screen.getByText("10,000.00")).toBeTruthy();
  });

  it("creates a reservation with deposit and treasury account", async () => {
    render(
      <MemoryRouter>
        <CartradeReservationsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("RES-1")).toBeTruthy());
    fireEvent.change(screen.getByLabelText("العربية"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("العميل"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("تاريخ نهاية الحجز"), { target: { value: "2026-12-30" } });
    fireEvent.change(screen.getByLabelText("العربون"), { target: { value: "15000" } });
    fireEvent.change(screen.getByLabelText("حساب الخزينة"), { target: { value: "9" } });
    fireEvent.click(screen.getByRole("button", { name: "تسجيل الحجز" }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        "/cartrade/reservations/",
        expect.objectContaining({ vehicle: 1, customer: 2, deposit_amount: 15000, treasury_account: 9 }),
      ),
    );
  });

  it("converts an active reservation to a sale", async () => {
    render(
      <MemoryRouter>
        <CartradeReservationsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("RES-1")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "تحويل لبيع" }));
    fireEvent.change(screen.getByLabelText("سعر البيع"), { target: { value: "130000" } });
    fireEvent.click(screen.getByRole("button", { name: "تحويل لبيع وترحيل الفاتورة" }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        "/cartrade/reservations/3/convert/",
        expect.objectContaining({ sale_price: 130000 }),
      ),
    );
  });

  it("releases a reservation from the vehicle row", async () => {
    mockVehicles("RESERVED");
    render(
      <MemoryRouter>
        <CartradeVehiclesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("CH-1")).toBeTruthy());
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "تحرير الحجز" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cartrade/reservations/9/cancel/", {}));
  });

  it("cancels an available vehicle from its row", async () => {
    mockVehicles("AVAILABLE");
    render(
      <MemoryRouter>
        <CartradeVehiclesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("CH-1")).toBeTruthy());
    fireEvent.click(screen.getByTitle("إجراءات أخرى"));
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/cartrade/vehicles/1/cancel/", {}));
  });

  it("shows the profitability report", async () => {
    render(
      <MemoryRouter>
        <CartradeProfitabilityPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("CH-1")).toBeTruthy());
    // صف الإجماليات صار جزءًا من التقرير: الرقم نفسه يظهر مرتين (صف العربية + الإجمالي).
    expect(screen.getAllByText("30,000.00").length).toBe(2);
  });
});
