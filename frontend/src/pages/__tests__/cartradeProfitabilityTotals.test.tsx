// بند ٤٣ — صف إجمالي ربحية العربيات كان يجمع تكلفة عربيات لم تُبع مع
// المباعة، فيقرأ القارئ 2,895,000 تكلفة مقابل 1,080,000 بيع و180,000 ربح
// وهي لا تجمع حسابيًا. الإجمالي الآن للمباعة وحدها، وتكلفة المخزون غير
// المباع وخسارة شطب التالف سطران منفصلان.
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
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet } from "../../api";
import { CartradeProfitabilityPage } from "../cartrade";

const get = apiGet as unknown as ReturnType<typeof vi.fn>;

const rows = [
  { chassis_number: "CH-1", status: "SOLD", sale_invoice_status: "POSTED", total_cost: "400000.00", sale_price: "480000.00", profit: "80000.00" },
  { chassis_number: "CH-2", status: "SOLD", sale_invoice_status: "POSTED", total_cost: "500000.00", sale_price: "600000.00", profit: "100000.00" },
  { chassis_number: "CH-3", status: "AVAILABLE", sale_invoice_status: null, total_cost: "1995000.00", sale_price: "0.00", profit: "0.00" },
  { chassis_number: "CH-4", status: "DAMAGED", sale_invoice_status: null, total_cost: "200000.00", sale_price: "0.00", profit: "-50000.00", write_off_loss: "50000.00" },
  // مرتجعة للمورّد: مرتجع الشراء عكس تكلفتها، فتكلفتها لا تُعدّ مخزونًا
  { chassis_number: "CH-5", status: "RETURNED", sale_invoice_status: null, total_cost: "300000.00", sale_price: "0.00", profit: "0.00" },
];

describe("ربحية العربيات — صف الإجمالي", () => {
  beforeEach(() => {
    get.mockReset();
    get.mockResolvedValue(rows);
  });

  it("يجمع المباع وحده ويُخرج المخزون وخسارة الشطب في سطر منفصل", async () => {
    render(
      <MemoryRouter>
        <CartradeProfitabilityPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("CH-1")).toBeTruthy());
    // الإجمالي = 900,000 تكلفة المباع، 1,080,000 بيع، 180,000 ربح — يجمع حسابيًا
    expect(screen.getByText("الإجمالي (المباعة)")).toBeTruthy();
    expect(screen.getByText("900,000.00")).toBeTruthy();
    expect(screen.getByText("1,080,000.00")).toBeTruthy();
    expect(screen.getByText("180,000.00")).toBeTruthy();
    // تكلفة العربية غير المباعة (1,995,000) لا تدخل إجمالي التكلفة
    expect(screen.queryByText("2,895,000.00")).toBeNull();
    const note = screen.getByText(/تكلفة المخزون غير المباع/);
    expect(note.textContent).toContain("1,995,000.00");
    expect(note.textContent).toContain("50,000.00");
    // العربية المرتجعة للمورّد (CH-5، 300,000) لا تزوّد سطر المخزون
    expect(note.textContent).not.toContain("2,295,000.00");
  });
});
