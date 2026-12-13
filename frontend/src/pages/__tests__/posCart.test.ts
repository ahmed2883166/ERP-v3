import { describe, expect, it } from "vitest";
import {
  buildPosItems,
  buildPriceOverrides,
  normalizeInvoiceDiscount,
  normalizeLineDiscount,
  normalizeQuantity,
  type PosCartLine,
} from "../posCart";

const line = (over: Partial<PosCartLine> = {}): PosCartLine => ({
  product: { id: 7, name: "صنف", sale_price: "100", tax_rate: "14" },
  quantity: 2,
  discount_amount: 0,
  ...over,
});

describe("POS cart payload", () => {
  it("never sends a price or a tax rate inside the item", () => {
    const items = buildPosItems([line({ discount_amount: 5 })]);
    expect(items).toEqual([{ product: 7, quantity: 2, discount_amount: 5 }]);
    expect(Object.keys(items[0])).not.toContain("unit_price");
    expect(Object.keys(items[0])).not.toContain("tax_rate");
  });

  it("carries the chosen batch for a batch-tracked line", () => {
    const items = buildPosItems([line({ batch: 12 })]);
    expect(items).toEqual([{ product: 7, quantity: 2, discount_amount: 0, batch: 12 }]);
  });

  it("carries the chosen serial numbers for a serial-tracked line", () => {
    const items = buildPosItems([line({ serial_numbers: ["SN-1", "SN-2"] })]);
    expect(items).toEqual([
      { product: 7, quantity: 2, discount_amount: 0, serial_numbers: ["SN-1", "SN-2"] },
    ]);
  });

  it("omits batch and serials for an untracked line", () => {
    const items = buildPosItems([line({ batch: null, serial_numbers: [] })]);
    expect(items).toEqual([{ product: 7, quantity: 2, discount_amount: 0 }]);
  });

  it("sends no overrides for a catalog cart", () => {
    expect(buildPriceOverrides([line(), line({ product: { id: 9, name: "ب", sale_price: 50 } })])).toEqual([]);
  });

  it("sends an override only for the lines the approver changed", () => {
    const overrides = buildPriceOverrides([
      line(),
      line({ product: { id: 9, name: "ب", sale_price: "50" }, override_price: 45 }),
    ]);
    expect(overrides).toEqual([{ product: 9, unit_price: 45 }]);
  });

  it("keeps an approved tax rate with the override", () => {
    expect(buildPriceOverrides([line({ override_price: 90, override_tax_rate: 0 })])).toEqual([
      { product: 7, unit_price: 90, tax_rate: 0 },
    ]);
  });

  it("clamps a bad quantity to a whole number of at least one", () => {
    expect(normalizeQuantity(0)).toBe(1);
    expect(normalizeQuantity(-3)).toBe(1);
    expect(normalizeQuantity(2.7)).toBe(2);
    expect(normalizeQuantity(Number.NaN)).toBe(1);
  });

  it("refuses a negative line discount and caps it at the line value", () => {
    expect(normalizeLineDiscount(-5, 200)).toBe(0);
    expect(normalizeLineDiscount(250, 200)).toBe(200);
    expect(normalizeLineDiscount(30, 200)).toBe(30);
  });

  it("refuses a negative invoice discount and caps it at the net subtotal", () => {
    expect(normalizeInvoiceDiscount(-1, 200)).toBe(0);
    expect(normalizeInvoiceDiscount(500, 200)).toBe(200);
    expect(normalizeInvoiceDiscount(20, 200)).toBe(20);
  });
});
