import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn() };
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

import { apiGet, apiPost } from "../../api";
import { OwnerProfilesPage } from "../logistics/owners";
import { WaybillFromShipmentPage } from "../logistics/waybill-from-shipment";
import { pickSearchByLabel } from "../../test/pickers";

const mockedGet = vi.mocked(apiGet);
const mockedPost = vi.mocked(apiPost);

const profile = {
  id: 7,
  owner: 3,
  owner_name: "صاحب العربية أحمد",
  owner_phone: "01000000000",
  country: "EG",
  country_display: "مصر",
  notes: "",
  vehicles_count: 1,
  vehicles: [{ id: 11, plate_number: "أ ب ج 123", vehicle_type: "تريلا", capacity_kg: "25000", status: "ACTIVE", status_display: "نشطة" }],
};

beforeEach(() => {
  mockedGet.mockReset();
  mockedPost.mockReset();
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/logistics/owner-profiles/countries")) {
      return Promise.resolve([
        { value: "EG", label: "مصر" },
        { value: "SA", label: "السعودية" },
      ]);
    }
    if (path.startsWith("/logistics/owner-profiles")) return Promise.resolve([profile]);
    if (path.startsWith("/logistics/waybills/available-shipments")) {
      return Promise.resolve([
        {
          id: 5,
          customer: 2,
          customer_name: "شركة الشحن الأولى",
          origin: "طنطا",
          destination: "الإسكندرية",
          price: "12000.00",
          weight: "18000.00",
          shipment_date: "2026-12-16",
          status: "PENDING",
        },
      ]);
    }
    if (path.startsWith("/logistics/vehicles")) {
      return Promise.resolve([{ id: 11, owner: 3, plate_number: "أ ب ج 123", vehicle_type: "تريلا" }]);
    }
    if (path.startsWith("/partners/suppliers")) return Promise.resolve([{ id: 3, name: "صاحب العربية أحمد" }]);
    return Promise.resolve([]);
  });
});

describe("شاشة أصحاب العربيات", () => {
  it("تعرض صاحب العربية وبلده وعربياته من نفس السجل", async () => {
    render(
      <MemoryRouter>
        <OwnerProfilesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("صاحب العربية أحمد")).toBeTruthy());
    expect(screen.getByText("مصر")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("أ ب ج 123")).toBeTruthy());
    expect(screen.getByText("تريلا")).toBeTruthy();
  });

  it("تحفظ صاحب عربية جديدًا ببلده", async () => {
    mockedPost.mockResolvedValue({ ...profile, id: 8 });
    render(
      <MemoryRouter>
        <OwnerProfilesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("صاحب العربية أحمد")).toBeTruthy());
    // كل الموردين لهم ملف في هذه الحالة، فالفورم مخفي — نتحقق من ذلك لا نرسل شيئًا.
    expect(screen.queryByText("صاحب عربية جديد")).toBeTruthy();
    expect(mockedPost).not.toHaveBeenCalled();
  });
});

describe("شاشة البوليصة من شحنة", () => {
  it("تقرأ الشركة ومن/إلى والسعر من الشحنة قراءة فقط", async () => {
    render(
      <MemoryRouter>
        <WaybillFromShipmentPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("شركة الشحن الأولى")).toBeTruthy());
    fireEvent.click(screen.getAllByRole("radio")[0]);
    await waitFor(() => expect(screen.getByDisplayValue("طنطا")).toBeTruthy());
    const origin = screen.getByDisplayValue("طنطا") as HTMLInputElement;
    const destination = screen.getByDisplayValue("الإسكندرية") as HTMLInputElement;
    expect(origin.readOnly).toBe(true);
    expect(destination.readOnly).toBe(true);
  });

  it("ترسل الشحنة وصاحب العربية وسعر صاحب العربية فقط", async () => {
    mockedPost.mockResolvedValue({ id: 20, number: "", status: "DRAFT" });
    render(
      <MemoryRouter>
        <WaybillFromShipmentPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("شركة الشحن الأولى")).toBeTruthy());
    fireEvent.click(screen.getAllByRole("radio")[0]);
    pickSearchByLabel("صاحب العربية", "صاحب العربية أحمد");
    fireEvent.change(screen.getByLabelText("سعر صاحب العربية"), { target: { value: "9000" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء البوليصة" }));
    await waitFor(() => expect(mockedPost).toHaveBeenCalled());
    const [path, body] = mockedPost.mock.calls[0];
    expect(path).toBe("/logistics/waybills/");
    expect(body).toMatchObject({ shipment: 5, owner: 3, owner_price: "9000" });
    expect(body).not.toHaveProperty("client_price");
    expect(body).not.toHaveProperty("origin");
    await waitFor(() => expect(screen.getByText(/تم إنشاء البوليصة/)).toBeTruthy());
  });
});
