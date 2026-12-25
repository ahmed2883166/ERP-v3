// ب7 (بند ١٩): زر «عكس الاستلام» في شاشة الشحنة.
// العكس موجود في الخادم ومحمي بحارس استهلاك الطبقات، وكان ناقصًا من الشاشة.
// الاختبار يثبت: الزر يظهر على الشحنة المستلمة فقط، ولا يبعت طلبًا لو أُلغي
// السبب أو كان فاضيًا، ويبعت السبب مقصوصًا عند كتابته.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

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
vi.mock("../../permissions", () => ({
  usePermissions: () => ({
    roles: ["admin"],
    permissions: ["foreigntrade:view", "foreigntrade:create", "foreigntrade:edit", "foreigntrade:post"],
    loading: false,
    hasPerm: () => true,
    hasCompanyPerm: () => true,
  }),
}));

import { apiGet, apiPost } from "../../api";
import { TradeShipmentDetailPage } from "../foreigntrade";

const get = apiGet as unknown as ReturnType<typeof vi.fn>;
const post = apiPost as unknown as ReturnType<typeof vi.fn>;

function shipment(overrides: Record<string, unknown> = {}) {
  return {
    id: 7,
    number: "FT-7",
    display_number: "FT-0007",
    direction: "IMPORT",
    direction_display: "استيراد",
    supplier: 3,
    supplier_name: "مورّد الصين",
    reference: "FT-UI",
    origin_country: "الصين",
    arrival_port: "الإسكندرية",
    bill_of_lading_no: "BL-1",
    shipping_date: "2026-12-01",
    arrival_date: "2026-12-10",
    exchange_rate: "50",
    allocation_method: "VALUE",
    allocation_method_display: "بالقيمة",
    warehouse: 1,
    warehouse_name: "المخزن الرئيسي",
    status: "CLEARED",
    status_display: "مستلمة",
    notes: "",
    goods_value: "50000",
    costs_total: "1500",
    customs_duty: "500",
    landed_total: "51500",
    total_quantity: "100",
    lines_count: 1,
    received_at: "2026-12-12T10:00:00Z",
    ...overrides,
  };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/foreigntrade/shipments/7"]}>
      <Routes>
        <Route path="/foreigntrade/shipments/:id" element={<TradeShipmentDetailPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("عكس استلام شحنة (ب7)", () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    post.mockResolvedValue({});
  });

  function routes(data: Record<string, unknown>) {
    get.mockImplementation((path: string) => {
      if (path.startsWith("/foreigntrade/shipments/7/")) return Promise.resolve(data);
      return Promise.resolve([]);
    });
  }

  it("shows the reversal action on a received shipment", async () => {
    routes(shipment());
    renderPage();
    expect(await screen.findByRole("button", { name: "عكس الاستلام" })).toBeTruthy();
  });

  it("hides the reversal action on a shipment that was not received", async () => {
    routes(shipment({ received_at: null, status: "ARRIVED", status_display: "وصلت" }));
    renderPage();
    await screen.findByText(/FT-0007/);
    expect(screen.queryByRole("button", { name: "عكس الاستلام" })).toBeNull();
  });

  it("does not send anything when the reason prompt is cancelled", async () => {
    routes(shipment());
    renderPage();
    const button = await screen.findByRole("button", { name: "عكس الاستلام" });
    const prompt = vi.spyOn(window, "prompt").mockReturnValue(null);
    fireEvent.click(button);
    await waitFor(() => expect(prompt).toHaveBeenCalled());
    expect(post).not.toHaveBeenCalled();
    prompt.mockRestore();
  });

  it("refuses an empty reason with a message and no request", async () => {
    routes(shipment());
    renderPage();
    const button = await screen.findByRole("button", { name: "عكس الاستلام" });
    const prompt = vi.spyOn(window, "prompt").mockReturnValue("   ");
    fireEvent.click(button);
    expect(await screen.findByText("اكتب سبب عكس الاستلام أولًا.")).toBeTruthy();
    expect(post).not.toHaveBeenCalled();
    prompt.mockRestore();
  });

  it("posts the trimmed reason to reverse-receipt", async () => {
    routes(shipment());
    renderPage();
    const button = await screen.findByRole("button", { name: "عكس الاستلام" });
    const prompt = vi.spyOn(window, "prompt").mockReturnValue("  سعر الصرف خطأ  ");
    fireEvent.click(button);
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/foreigntrade/shipments/7/reverse-receipt/", {
        reason: "سعر الصرف خطأ",
      }),
    );
    prompt.mockRestore();
  });
});
