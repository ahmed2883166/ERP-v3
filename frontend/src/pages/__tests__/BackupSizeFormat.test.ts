// بند ١٤١: حجم النسخة الاحتياطية — كانت تُعرض بالميجابايت وحدها، فنسخة
// ٣٫٤ ج.ب تظهر «٣٤٨١.٦ م.ب».
import { describe, expect, it } from "vitest";
import { fmtSize } from "../backup/Backup";

describe("حجم النسخة الاحتياطية", () => {
  it("يعرض الجيجابايت لما يتجاوزها", () => {
    expect(fmtSize(2.5 * 1024 ** 3)).toBe("2.50 ج.ب");
    expect(fmtSize(1024 ** 3)).toBe("1.00 ج.ب");
  });

  it("يبقي الميجابايت والكيلوبايت والبايت كما هي", () => {
    expect(fmtSize(5 * 1024 ** 2)).toBe("5.0 م.ب");
    expect(fmtSize(1024 ** 3 - 1)).toBe("1024.0 م.ب");
    expect(fmtSize(2 * 1024)).toBe("2.0 ك.ب");
    expect(fmtSize(512)).toBe("512 بايت");
    expect(fmtSize(null)).toBe("—");
  });
});
