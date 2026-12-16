// شاشات نقل البضائع الجديدة: قائمة البلاد ترفض التكرار، والشحنة تاخد البلد من القائمة.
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

import { apiDelete, apiGet, apiPatch, apiPost } from "../../api";
import { CitiesPage } from "../logistics/cities";
import { ShipmentsPage } from "../logistics/shipments";

const CITIES = [
  { id: 1, name: "طنطا", is_active: true },
  { id: 2, name: "الإسكندرية", is_active: true },
];

function mockGet(overrides: Record<string, unknown> = {}) {
  vi.mocked(apiGet).mockImplementation(async (path: string) => {
    for (const [key, value] of Object.entries(overrides)) {
      if (path.startsWith(key)) return value as never;
    }
    if (path.startsWith("/logistics/cities")) return CITIES as never;
    if (path.startsWith("/logistics/shipments")) return [] as never;
    if (path.startsWith("/partners/customers")) return [{ id: 9, name: "شركة الدلتا" }] as never;
    if (path.startsWith("/retail/products"))
      return [
        { id: 5, name: "حديد تسليح", tax_rate: "14" },
        { id: 6, name: "قمح", tax_rate: "0" },
      ] as never;
    return [] as never;
  });
}

beforeEach(() => {
  vi.mocked(apiGet).mockReset();
  vi.mocked(apiPost).mockReset();
  mockGet();
});

describe("أسماء البلاد — إدراج البلد لا يقبل التكرار", () => {
  it("يعرض البلد المكرر برسالة الخادم العربية بلا اسم الحقل", async () => {
    vi.mocked(apiPost).mockRejectedValue(
      new Error("name: البلد «طنطا» موجود بالفعل في القائمة — لا يُضاف مرتين."),
    );
    render(<MemoryRouter><CitiesPage /></MemoryRouter>);
    await screen.findByText("طنطا");

    fireEvent.change(screen.getByLabelText("اسم البلد"), { target: { value: "طنطا " } });
    fireEvent.click(screen.getByRole("button", { name: "إدراج البلد" }));

    const message = await screen.findByText(/موجود بالفعل في القائمة/);
    expect(message.textContent).not.toContain("name:");
    expect(vi.mocked(apiPost)).toHaveBeenCalledWith("/logistics/cities/", { name: "طنطا" });
  });

  it("يضيف بلدًا جديدًا ويظهر رسالة النجاح", async () => {
    vi.mocked(apiPost).mockResolvedValue({ id: 3, name: "أسوان" } as never);
    render(<MemoryRouter><CitiesPage /></MemoryRouter>);
    await screen.findByText("طنطا");

    fireEvent.change(screen.getByLabelText("اسم البلد"), { target: { value: "أسوان" } });
    fireEvent.click(screen.getByRole("button", { name: "إدراج البلد" }));

    await screen.findByText(/تم إدراج «أسوان»/);
    expect(vi.mocked(apiPost)).toHaveBeenCalledWith("/logistics/cities/", { name: "أسوان" });
  });
});

describe("الشحنة — من/إلى من قائمة البلاد والحالة الضريبية", () => {
  it("يرفض نفس البلد في «من» و«إلى» قبل الإرسال", async () => {
    render(<MemoryRouter><ShipmentsPage /></MemoryRouter>);
    await screen.findByRole("tab", { name: "شحنة جديدة" });
    fireEvent.click(screen.getByRole("tab", { name: "شحنة جديدة" }));

    fireEvent.change(await screen.findByLabelText("الشركة المشحون لها"), { target: { value: "9" } });
    fireEvent.change(screen.getByLabelText("من (بلد)"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("إلى (بلد)"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("السعر"), { target: { value: "12000" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ الشحنة" }));

    await screen.findByText(/لازم تكون بلدًا مختلفًا/);
    expect(vi.mocked(apiPost)).not.toHaveBeenCalled();
  });

  it("يعرض الحالة الضريبية من كود الصنف، وبلا صنف = معفى", async () => {
    render(<MemoryRouter><ShipmentsPage /></MemoryRouter>);
    await screen.findByRole("tab", { name: "شحنة جديدة" });
    fireEvent.click(screen.getByRole("tab", { name: "شحنة جديدة" }));

    expect(await screen.findByText(/معفى \(بلا صنف مسجل\)/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("المنتج (صنف مسجل)"), { target: { value: "5" } });
    await waitFor(() => expect(screen.getByText(/خاضع للضريبة 14%/)).toBeTruthy());
  });

  it("يرسل البلدين كمعرّفات من القائمة", async () => {
    vi.mocked(apiPost).mockResolvedValue({ id: 11 } as never);
    render(<MemoryRouter><ShipmentsPage /></MemoryRouter>);
    await screen.findByRole("tab", { name: "شحنة جديدة" });
    fireEvent.click(screen.getByRole("tab", { name: "شحنة جديدة" }));

    fireEvent.change(await screen.findByLabelText("الشركة المشحون لها"), { target: { value: "9" } });
    fireEvent.change(screen.getByLabelText("من (بلد)"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("إلى (بلد)"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("السعر"), { target: { value: "9000" } });
    fireEvent.change(screen.getByLabelText("أو اسم المنتج"), { target: { value: "حديد تسليح" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ الشحنة" }));

    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalled());
    const [path, payload] = vi.mocked(apiPost).mock.calls[0];
    expect(path).toBe("/logistics/shipments/");
    expect(payload).toMatchObject({ customer: 9, from_city: 1, to_city: 2, price: "9000", product_name: "حديد تسليح" });
  });
});

describe("الشحنة — تعديل وحذف من الجدول", () => {
  const row = {
    id: 21,
    customer: 9,
    customer_name: "شركة الدلتا",
    from_city: 1,
    from_city_name: "طنطا",
    to_city: 2,
    to_city_name: "الإسكندرية",
    product: null,
    product_name: "حديد تسليح",
    price: "9000",
    weight: "1200",
    shipment_date: "2026-12-10",
    status: "PENDING",
    tax_status_display: "معفى",
  };

  it("تعديل شحنة يحفظ بـPATCH على نفس الشحنة", async () => {
    mockGet({ "/logistics/shipments": [row] });
    vi.mocked(apiPatch).mockResolvedValue({ id: 21 } as never);
    render(<MemoryRouter><ShipmentsPage /></MemoryRouter>);
    await screen.findAllByText("شركة الدلتا");

    fireEvent.click(screen.getByRole("button", { name: "تعديل" }));
    fireEvent.change(await screen.findByLabelText("السعر"), { target: { value: "9500" } });
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));

    await waitFor(() => expect(vi.mocked(apiPatch)).toHaveBeenCalled());
    const [path, payload] = vi.mocked(apiPatch).mock.calls[0];
    expect(path).toBe("/logistics/shipments/21/");
    expect(payload).toMatchObject({ from_city: 1, to_city: 2, price: "9500" });
  });

  it("حذف شحنة بعد التأكيد يرسل DELETE", async () => {
    mockGet({ "/logistics/shipments": [row] });
    vi.mocked(apiDelete).mockResolvedValue(undefined as never);
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<MemoryRouter><ShipmentsPage /></MemoryRouter>);
    await screen.findAllByText("شركة الدلتا");

    fireEvent.click(screen.getByRole("button", { name: "حذف" }));
    await waitFor(() => expect(vi.mocked(apiDelete)).toHaveBeenCalledWith("/logistics/shipments/21/"));
    confirmSpy.mockRestore();
  });
});
