// بند ٤١ — «مشاهدة فقط» كان يشوف نماذج تعديل السيارات (إضافة/حجز/مصروف)
// وأزرار الصفوف، فيرسلها وترتد 403. المطلوب: النماذج تُخفى بلا صلاحية،
// والقائمة تُعرض عادي.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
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
    user: { id: 2, username: "viewer", role: "viewer", company: 1, is_superuser: false },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
// المشاهد: عرض فقط، بلا create/edit.
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: ["viewer"],
    permissions: ["cartrade:view"],
    loading: false,
    hasPerm: (code: string) => code === "cartrade:view",
    hasCompanyPerm: () => false,
  }),
}));

import { apiGet } from "../../api";
import {
  CartradeExpensesPage,
  CartradeReservationsPage,
  CartradeVehiclesPage,
} from "../cartrade";

const get = apiGet as unknown as ReturnType<typeof vi.fn>;

function route(path: string): unknown {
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
  if (path.startsWith("/core/branches")) return [{ id: 5, name_ar: "الفرع الرئيسي" }];
  if (path.startsWith("/retail/products")) return [{ id: 11, name: "شاحنة", tracking_mode: "SERIAL" }];
  if (path.startsWith("/partners/customers")) return [{ id: 2, name: "عميل" }];
  if (path.startsWith("/partners/suppliers")) return [{ id: 4, name: "مورد" }];
  if (path.startsWith("/treasury/accounts")) return [{ id: 9, name_ar: "خزينة" }];
  return [];
}

beforeEach(() => {
  get.mockReset();
  get.mockImplementation((path: string) => Promise.resolve(route(path)));
});

describe("شاشات كارتريد للمشاهد", () => {
  it("لا تعرض نموذج إضافة عربية ولا أزرار الصفوف", async () => {
    render(
      <MemoryRouter>
        <CartradeVehiclesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("CH-1")).toBeTruthy());
    expect(screen.queryByText("إضافة عربية")).toBeNull();
    expect(screen.queryByText("حجز")).toBeNull();
    expect(screen.queryByText("إلغاء")).toBeNull();
  });

  it("لا تعرض نموذج مصروف جديد", async () => {
    render(
      <MemoryRouter>
        <CartradeExpensesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(screen.queryByText("مصروف جديد")).toBeNull();
  });

  it("لا تعرض نموذج حجز جديد", async () => {
    render(
      <MemoryRouter>
        <CartradeReservationsPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(get).toHaveBeenCalled());
    expect(screen.queryByText("حجز جديد")).toBeNull();
  });
});
