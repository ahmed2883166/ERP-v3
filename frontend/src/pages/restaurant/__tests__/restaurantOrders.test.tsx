// شاشة المطعم: القائمة، إنشاء طلب بضريبة البنود، المرتجع الجزئي، وإلغاء
// الطلب المدفوع بسبب إلزامي.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
    apiDelete: vi.fn(),
  };
});
vi.mock("../../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
let perms: string[] = [];
vi.mock("../../../permissions", () => ({
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: (code: string) => perms.includes(code),
  }),
}));

import { apiGet, apiPost } from "../../../api";
import {
  RestaurantOrderDetailPage,
  RestaurantOrderNewPage,
  RestaurantOrdersPage,
  draftTotals,
  lineTax,
  remainingQuantity,
} from "../RestaurantOrders";

const get = vi.mocked(apiGet);
const post = vi.mocked(apiPost);

const menu = [
  { id: 1, name: "كشري", category: "أطباق", price: "50.00", is_available: true },
  { id: 2, name: "عصير", category: "مشروبات", price: "20.00", is_available: true },
];

const paidOrder = {
  id: 7,
  branch: 1,
  branch_name: "الرئيسي",
  table_number: "5",
  status: "PAID",
  subtotal: "100.00",
  tax_total: "14.00",
  total_amount: "114.00",
  created_at: "2026-12-16T10:00:00Z",
  notes: "",
  returns: [],
  lines: [
    {
      id: 71,
      menu_item: 1,
      description: "كشري",
      quantity: "2.000",
      unit_price: "50.00",
      tax_rate: "14.00",
      returned_quantity: "0.000",
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  perms = ["restaurant:view", "restaurant:edit", "restaurant:create"];
  get.mockImplementation((path: string) => {
    if (path.startsWith("/restaurant/menu-items")) return Promise.resolve(menu as never);
    if (path.startsWith("/core/branches"))
      return Promise.resolve([{ id: 1, name: "الرئيسي" }] as never);
    // القائمة أولًا: مسارها يبدأ بنفس بادئة مسار الطلب الواحد.
    if (path.startsWith("/restaurant/orders/?"))
      return Promise.resolve([
        paidOrder,
        { ...paidOrder, id: 8, table_number: "6", status: "PENDING", returns: [] },
      ] as never);
    if (path.startsWith("/restaurant/orders/")) return Promise.resolve(paidOrder as never);
    return Promise.resolve([] as never);
  });
  post.mockResolvedValue({ id: 9 } as never);
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

// ---------- منطق الحساب ----------
describe("حساب الضريبة والمتبقي", () => {
  it("ضريبة البند بنسبته مقرّبة لقرشين", () => {
    expect(lineTax(100, 14)).toBe(14);
    expect(lineTax(33.33, 14)).toBe(4.67);
  });

  it("المتبقي = الكمية − المرتجع ولا يكون سالبًا", () => {
    expect(remainingQuantity({ menu_item: 1, quantity: "2", unit_price: "50", tax_rate: "14", returned_quantity: "0.5" })).toBe(1.5);
    expect(remainingQuantity({ menu_item: 1, quantity: "1", unit_price: "50", tax_rate: "14", returned_quantity: "3" })).toBe(0);
  });

  it("إجماليات الطلب من البنود", () => {
    const totals = draftTotals([
      { menu_item: "1", description: "كشري", quantity: "2", unit_price: "50", tax_rate: "14" },
      { menu_item: "2", description: "عصير", quantity: "1", unit_price: "20", tax_rate: "0" },
    ]);
    expect(totals.subtotal).toBe(120);
    expect(totals.tax).toBe(14);
    expect(totals.total).toBe(134);
  });
});

// ---------- القائمة ----------
describe("قائمة الطلبات", () => {
  it("تعرض الحالة والفرع والإجمالي والضريبة وتفلتر بالحالة", async () => {
    render(
      <MemoryRouter initialEntries={["/restaurant/orders"]}>
        <RestaurantOrdersPage />
      </MemoryRouter>,
    );
    const row7 = (await screen.findByText("#7")).closest("tr") as HTMLElement;
    expect(within(row7).getByText("مدفوع")).toBeTruthy();
    expect(within(row7).getByText("الرئيسي")).toBeTruthy();
    expect(within(row7).getByText("114.00")).toBeTruthy();
    const row8 = screen.getByText("#8").closest("tr") as HTMLElement;
    expect(within(row8).getByText("قيد الانتظار")).toBeTruthy();

    // شريحة الفلتر (وليس شارة الحالة داخل الصف)
    fireEvent.click(screen.getAllByRole("button", { name: "مدفوع" })[0]);
    await waitFor(() => expect(screen.queryByText("#8")).toBeNull());
    expect(screen.getByText("#7")).toBeTruthy();
  });
});

// ---------- إنشاء طلب ----------
describe("إنشاء طلب", () => {
  it("اختيار الصنف يعبّي السعر ويُرسل البنود بالضريبة", async () => {
    render(
      <MemoryRouter initialEntries={["/restaurant/orders/new"]}>
        <Routes>
          <Route path="/restaurant/orders/new" element={<RestaurantOrderNewPage />} />
          <Route path="/restaurant/orders/:id" element={<div>تفاصيل</div>} />
        </Routes>
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByLabelText("رقم الطاولة *"), {
      target: { value: "9" },
    });
    const itemSelect = await screen.findByLabelText("الصنف");
    await screen.findByRole("option", { name: /كشري/ });
    fireEvent.change(itemSelect, { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("الكمية"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("ضريبة البند %"), { target: { value: "14" } });

    expect(
      screen.getByTestId("order-totals").textContent?.replace(/\s+/g, " "),
    ).toContain("الإجمالي: 114.00");

    fireEvent.click(screen.getByRole("button", { name: "حفظ الطلب" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    const body = post.mock.calls[0][1] as {
      table_number: string;
      lines: { menu_item: number; quantity: number; unit_price: number; tax_rate: number }[];
    };
    expect(body.table_number).toBe("9");
    expect(body.lines).toHaveLength(1);
    expect(body.lines[0]).toMatchObject({
      menu_item: 1,
      quantity: 2,
      unit_price: 50,
      tax_rate: 14,
    });
  });
});

// ---------- تفاصيل ومرتجع ----------
describe("تفاصيل الطلب والمرتجع الجزئي", () => {
  it("يحسب المرتجع ويعيده للخادم بالكميات", async () => {
    render(
      <MemoryRouter initialEntries={["/restaurant/orders/7"]}>
        <Routes>
          <Route path="/restaurant/orders/:id" element={<RestaurantOrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText(/طلب طاولة 5/)).toBeTruthy();

    const qty = await screen.findByLabelText("كمية ترجيع كشري");
    fireEvent.change(qty, { target: { value: "1" } });
    // نصف الطلب: 50 قبل الضريبة و7 ضريبة.
    expect(
      screen.getByTestId("return-totals").textContent?.replace(/\s+/g, " "),
    ).toContain("المبلغ المرتجع: 57.00");

    fireEvent.click(screen.getByRole("button", { name: "تسجيل المرتجع" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][0]).toBe("/restaurant/orders/7/returns/");
    expect(post.mock.calls[0][1]).toMatchObject({
      lines: [{ line: 71, quantity: 1 }],
    });
  });

  it("يرفض كمية أكبر من المتبقي قبل الإرسال", async () => {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/restaurant/orders/"))
        return Promise.resolve({
          ...paidOrder,
          lines: [{ ...paidOrder.lines[0], returned_quantity: "1.500" }],
        } as never);
      return Promise.resolve([] as never);
    });

    render(
      <MemoryRouter initialEntries={["/restaurant/orders/7"]}>
        <Routes>
          <Route path="/restaurant/orders/:id" element={<RestaurantOrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    const qty = await screen.findByLabelText("كمية ترجيع كشري");
    fireEvent.change(qty, { target: { value: "1" } });
    fireEvent.click(screen.getByRole("button", { name: "تسجيل المرتجع" }));
    expect(await screen.findByText(/أكبر من المتبقي/)).toBeTruthy();
    expect(post).not.toHaveBeenCalled();
  });
});

// ---------- إلغاء الطلب المدفوع ----------
describe("إلغاء الطلب المدفوع", () => {
  it("السبب إلزامي ثم يُرسل مع الإلغاء", async () => {
    render(
      <MemoryRouter initialEntries={["/restaurant/orders/7"]}>
        <Routes>
          <Route path="/restaurant/orders/:id" element={<RestaurantOrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "إلغاء الطلب المدفوع" }));
    fireEvent.click(screen.getByRole("button", { name: "تأكيد الإلغاء" }));
    expect(await screen.findByText(/سبب الإلغاء إلزامي/)).toBeTruthy();
    expect(post).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("سبب الإلغاء"), {
      target: { value: "العميل ألغى بعد الدفع" },
    });
    fireEvent.click(screen.getByRole("button", { name: "تأكيد الإلغاء" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][0]).toBe("/restaurant/orders/7/cancel/");
    expect(post.mock.calls[0][1]).toMatchObject({ reason: "العميل ألغى بعد الدفع" });
  });

  it("لا يظهر لطلب عليه مرتجع أو غير مدفوع", async () => {
    get.mockImplementation((path: string) =>
      Promise.resolve(
        (path.startsWith("/restaurant/orders/")
          ? {
              ...paidOrder,
              returns: [
                { id: 1, return_date: "2026-12-16", subtotal: "50.00", tax_total: "7.00", total: "57.00", reason: "طبق رجع" },
              ],
            }
          : []) as never,
      ),
    );
    render(
      <MemoryRouter initialEntries={["/restaurant/orders/7"]}>
        <Routes>
          <Route path="/restaurant/orders/:id" element={<RestaurantOrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByText(/طلب طاولة 5/);
    expect(screen.queryByRole("button", { name: "إلغاء الطلب المدفوع" })).toBeNull();
    expect(screen.getByText("طبق رجع")).toBeTruthy();
  });
});
