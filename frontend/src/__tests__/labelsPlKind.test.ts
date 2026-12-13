import { describe, expect, it } from "vitest";

import { plKindAr } from "../labels";

describe("plKindAr — نوع صف معاينة إقفال السنة", () => {
  it("يعرض الإيراد «إيراد» بنوع الخادم بحروف صغيرة", () => {
    expect(plKindAr("revenue")).toBe("إيراد");
    expect(plKindAr("REVENUE")).toBe("إيراد");
  });

  it("يعرض المصروف «مصروف»", () => {
    expect(plKindAr("expense")).toBe("مصروف");
    expect(plKindAr(undefined)).toBe("مصروف");
  });
});
