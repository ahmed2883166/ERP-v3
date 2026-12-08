import { describe, expect, it } from "vitest";
import { computePosTotals } from "../posTotals";

describe("POS totals match server tax equation", () => {
  it("applies invoice discount before tax", () => {
    const totals = computePosTotals(
      [{ quantity: 1, unit_price: 100, tax_rate: 14, discount_amount: 0 }],
      10,
    );
    expect(totals.taxTotal).toBe(12.6);
    expect(totals.total).toBe(102.6);
    expect(totals.lineTotals).toEqual([102.6]);
  });

  it("distributes invoice discount proportionally across tax rates", () => {
    const totals = computePosTotals(
      [
        { quantity: 1, unit_price: 100, tax_rate: 14, discount_amount: 0 },
        { quantity: 1, unit_price: 100, tax_rate: 0, discount_amount: 0 },
      ],
      20,
    );
    expect(totals.taxTotal).toBe(12.6);
    expect(totals.total).toBe(192.6);
    expect(totals.lineTotals).toEqual([102.6, 90]);
  });
});
