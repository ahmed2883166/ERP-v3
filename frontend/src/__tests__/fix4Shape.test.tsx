// شكل الدفعة الرابعة: كارت الصنف الواحد ورابطه من أي شاشة.
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../auth", () => ({
  useAuth: () => ({ user: { id: 1, company: 42, branch: 1 }, authed: true, loading: false }),
}));

const CARD = {
  product: {
    id: 7, name: "كرتون مضلع 5 طبقات", sku: "100214", barcode: "622100214",
    unit: "قطعة", category_name: "تغليف", sale_price: "45.00",
    average_cost: "32.0000", tax_rate: "14.00", has_image: false,
  },
  stock_by_warehouse: [
    { warehouse_id: 1, warehouse_name: "المخزن الرئيسي", branch_name: "الرئيسي", quantity: "1240.000", average_cost: "32.00", value: "39680.00" },
  ],
  totals: { quantity: "1240.000", value: "39680.00", quantity_in: "1740.000", quantity_out: "500.000" },
  movements: [
    {
      id: 2, date: "2026-12-20", kind: "SALE", kind_display: "بيع", direction: "out",
      quantity: "500.000", unit_price: "45.00", warehouse_name: "المخزن الرئيسي",
      branch_name: "الرئيسي", document: "INV-00007", document_label: "فاتورة بيع",
      partner_name: "شركة النور للبلاستيك", balance_after: "1240.000",
    },
  ],
  buyers: [
    { partner_name: "شركة النور للبلاستيك", quantity: "500.000", amount: "22500.00", documents: 1, last_date: "2026-12-20", last_price: "45.00" },
  ],
  suppliers: [
    { partner_name: "مصنع الورق الحديث", quantity: "1740.000", amount: "55680.00", documents: 1, last_date: "2026-12-18", last_price: "32.00" },
  ],
  last_prices: { last_sale_price: "45.00", last_sale_date: "2026-12-20", last_purchase_price: "32.00", last_purchase_date: "2026-12-18" },
  profitability: { revenue: "22500.00", cogs: "16000.00", gross_profit: "6500.00", margin_percent: "28.89" },
};

vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return {
    ...original,
    apiGet: vi.fn((path: string) => {
      if (path.includes("/item-card/")) return Promise.resolve(CARD);
      if (path.includes("/warehouses/warehouses/"))
        return Promise.resolve([{ id: 1, name: "المخزن الرئيسي" }]);
      return Promise.resolve([]);
    }),
  };
});

import ItemCardPage from "../pages/ItemCard";
import { ProductCardLink } from "../components/ProductCard";

describe("كارت الصنف", () => {
  it("يعرض المخزون والحركات ومين اشترى ومين ورّد والربحية", async () => {
    render(
      <MemoryRouter initialEntries={["/retail/products/7/card"]}>
        <Routes>
          <Route path="/retail/products/:id/card" element={<ItemCardPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("كرتون مضلع 5 طبقات")).toBeTruthy());
    expect(screen.getByText(/كود 100214/)).toBeTruthy();
    expect(screen.getByText("المتبقي في المخزون")).toBeTruthy();
    expect(screen.getByText("مين اشترى")).toBeTruthy();
    expect(screen.getByText("مين ورّد")).toBeTruthy();
    expect(screen.getByText("مجمل الربح")).toBeTruthy();
    expect(screen.getAllByText("شركة النور للبلاستيك").length).toBeGreaterThan(0);
    expect(screen.getByText(/فاتورة بيع INV-00007/)).toBeTruthy();
  });

  it("اسم الصنف رابط يفتح كارته الواحد", () => {
    render(
      <MemoryRouter>
        <ProductCardLink productId={7} name="كرتون مضلع" />
      </MemoryRouter>,
    );
    const link = screen.getByRole("link", { name: "كرتون مضلع" });
    expect(link.getAttribute("href")).toBe("/retail/products/7/card");
  });
});
