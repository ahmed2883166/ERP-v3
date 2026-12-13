import { describe, expect, it } from "vitest";

import { availableByProduct, stockWarning } from "../invoiceStock";

describe("تحذير المخزون في سطر فاتورة البيع", () => {
  it("يجمع أرصدة الصنف عبر مخازن الفرع", () => {
    const map = availableByProduct([
      { product: 1, quantity: "2.000" },
      { product: 1, quantity: 3 },
      { product: 2, quantity: "0" },
    ]);
    expect(map.get(1)).toBe(5);
    expect(map.get(2)).toBe(0);
  });

  it("يعطي نص التحذير فقط عند زيادة الكمية على المتاح", () => {
    expect(stockWarning(5, 5)).toBeNull();
    expect(stockWarning(5, 3)).toBeNull();
    expect(stockWarning(2, 3)).toBe("المتاح 2 فقط — الكمية أكبر من المخزون");
    expect(stockWarning(0, 1)).toBe("المتاح 0 فقط — الكمية أكبر من المخزون");
    expect(stockWarning(5, 0)).toBeNull();
  });
});
