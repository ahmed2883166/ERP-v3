import { describe, expect, it } from "vitest";
import { previewSalesInvoiceTotals } from "../invoiceTotals";

const product = { id: 1, tax_rate: "14.00" };

describe("sales invoice totals preview", () => {
  it("shows subtotal, customer discount, rate tax, and final total in invoice currency", () => {
    const result = previewSalesInvoiceTotals({
      lines: [{ product: "1", quantity: 3, price: 1250 }],
      products: [product],
      customer: { discount_percent: 0, discount_fixed: 0 },
      adjustments: [],
      selectedAdjustments: {},
      exchangeRate: 1,
    });
    expect(result).toMatchObject({
      subtotal: 3750,
      discount: 0,
      taxTotal: 525,
      total: 4275,
      taxes: [{ rate: 14, amount: 525 }],
    });
  });

  it("allocates customer discount before rounding each line tax like the backend", () => {
    const result = previewSalesInvoiceTotals({
      lines: [
        { product: "1", quantity: 1, price: 100 },
        { product: "1", quantity: 1, price: 50 },
      ],
      products: [product],
      customer: { discount_percent: 10 },
      adjustments: [],
      selectedAdjustments: {},
      exchangeRate: 1,
    });
    expect(result.subtotal).toBe(150);
    expect(result.discount).toBe(15);
    expect(result.taxTotal).toBe(18.9);
    expect(result.total).toBe(153.9);
  });

  it("subtracts the price-list line discount before the document discount and tax", () => {
    // فاتورة 2 × 90 بخصم بند 18 (10% من قائمة الأسعار) وخصم مستند 5%:
    // الأساس 162، خصم القائمة 8.10، ضريبة 14% على 153.90 = 21.546 ⇒ 21.55
    const result = previewSalesInvoiceTotals({
      lines: [{ product: "1", quantity: 2, price: 90, discount_amount: 18 }],
      products: [product],
      customer: { discount_percent: 5 },
      adjustments: [],
      selectedAdjustments: {},
      exchangeRate: 1,
    });
    expect(result.subtotal).toBe(162);
    expect(result.discount).toBe(8.1);
    expect(result.taxTotal).toBe(21.55);
    expect(result.total).toBe(175.45);
  });

  it("adds and deducts customer adjustments, including their signed tax", () => {
    const result = previewSalesInvoiceTotals({
      lines: [{ product: "1", quantity: 1, price: 100 }],
      products: [product],
      customer: { discount_percent: 10 },
      adjustments: [
        { id: 3, name: "رسم خدمة", kind: "ADDITION", calc_type: "FIXED", value: 10, tax_rate: 14 },
        { id: 4, name: "خصم توصيل", kind: "DEDUCTION", calc_type: "PERCENT", value: 5, tax_rate: 0 },
      ],
      selectedAdjustments: { 3: "", 4: "" },
      exchangeRate: 1,
    });
    expect(result).toMatchObject({
      subtotal: 100,
      discount: 10,
      additions: 10,
      deductions: 4.5,
      taxTotal: 14,
      total: 109.5,
    });
  });

  it("does not invent a converted amount for a fixed foreign-currency adjustment", () => {
    const result = previewSalesInvoiceTotals({
      lines: [{ product: "1", quantity: 1, price: 100 }],
      products: [product],
      adjustments: [
        { id: 3, name: "رسم ثابت", kind: "ADDITION", calc_type: "FIXED", value: 10, tax_rate: 14 },
      ],
      selectedAdjustments: { 3: "" },
      exchangeRate: null,
    });
    expect(result.exchangeRateMissing).toBe(true);
    expect(result.total).toBeNull();
  });
});
