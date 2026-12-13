// صيغة التاريخ الطويلة للطباعة الرسمية: «13 ديسمبر 2026».
import { describe, expect, it } from "vitest";
import { fmtDateArLong, fmtPeriodArLong } from "../datesAr";

describe("fmtDateArLong", () => {
  it("يحوّل ISO إلى يوم + شهر عربي + سنة", () => {
    expect(fmtDateArLong("2026-12-13")).toBe("13 ديسمبر 2026");
    expect(fmtDateArLong("2026-01-01")).toBe("1 يناير 2026");
    expect(fmtDateArLong("2027-07-31")).toBe("31 يوليو 2027");
  });

  it("يعرض كل الشهور بالأسماء العربية", () => {
    const months = Array.from({ length: 12 }, (_, i) =>
      fmtDateArLong(`2026-${String(i + 1).padStart(2, "0")}-05`),
    );
    expect(months).toEqual([
      "5 يناير 2026",
      "5 فبراير 2026",
      "5 مارس 2026",
      "5 أبريل 2026",
      "5 مايو 2026",
      "5 يونيو 2026",
      "5 يوليو 2026",
      "5 أغسطس 2026",
      "5 سبتمبر 2026",
      "5 أكتوبر 2026",
      "5 نوفمبر 2026",
      "5 ديسمبر 2026",
    ]);
  });

  it("الفارغ شرطة وغير التاريخ يُعاد كما هو", () => {
    expect(fmtDateArLong(null)).toBe("—");
    expect(fmtDateArLong("")).toBe("—");
    expect(fmtDateArLong("غير محدد")).toBe("غير محدد");
  });

  it("الفترة المطبوعة", () => {
    expect(fmtPeriodArLong("2026-12-01", "2026-12-31")).toBe(
      "من 1 ديسمبر 2026 إلى 31 ديسمبر 2026",
    );
  });
});
