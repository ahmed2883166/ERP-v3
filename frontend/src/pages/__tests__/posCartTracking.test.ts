import { describe, expect, it } from "vitest";

import {
  buildPosItems,
  buildPosPreviewItems,
  linesMissingTracking,
  type PosCartLine,
} from "../posCart";

const line = (over: Partial<PosCartLine> = {}): PosCartLine => ({
  product: { id: 5, name: "صنف", sale_price: 100, tracking_mode: "BATCH" },
  quantity: 2,
  discount_amount: 0,
  ...over,
});

describe("حمولة نقطة البيع مع التتبع", () => {
  it("تحمل التشغيلة والسيريالات في بند البيع", () => {
    const items = buildPosItems([
      line({ batch: 3, batch_label: "B-3" }),
      line({
        product: { id: 6, name: "سيريال", sale_price: 50, tracking_mode: "SERIAL" },
        quantity: 2,
        serial_numbers: ["SN-1", "SN-2"],
      }),
    ]);
    expect(items[0]).toEqual({ product: 5, quantity: 2, discount_amount: 0, batch: 3 });
    expect(items[1].serial_numbers).toEqual(["SN-1", "SN-2"]);
  });

  it("بند المعاينة بلا تشغيلة (المعاينة بلا فرع) ومع سيريالات (عددها يُتحقق منه)", () => {
    const items = buildPosPreviewItems([
      line({ batch: 3 }),
      line({
        product: { id: 6, name: "سيريال", sale_price: 50, tracking_mode: "SERIAL" },
        quantity: 2,
        serial_numbers: ["SN-1", "SN-2"],
      }),
    ]);
    expect(items[0].batch).toBeUndefined();
    expect(items[1].serial_numbers).toEqual(["SN-1", "SN-2"]);
  });

  it("يكشف البنود المتتبعة الناقصة الاختيار", () => {
    expect(linesMissingTracking([line()])).toHaveLength(1);
    expect(linesMissingTracking([line({ batch: 3 })])).toHaveLength(0);
    const serialLine = line({
      product: { id: 6, name: "سيريال", sale_price: 50, tracking_mode: "SERIAL" },
      quantity: 2,
      serial_numbers: ["SN-1"],
    });
    expect(linesMissingTracking([serialLine])).toHaveLength(1);
    expect(linesMissingTracking([{ ...serialLine, serial_numbers: ["SN-1", "SN-2"] }])).toHaveLength(0);
  });

  it("صنف غير متتبع لا يحتاج اختيارًا", () => {
    expect(linesMissingTracking([line({ product: { id: 9, name: "عادي", sale_price: 10, tracking_mode: "NONE" } })])).toHaveLength(0);
  });
});
