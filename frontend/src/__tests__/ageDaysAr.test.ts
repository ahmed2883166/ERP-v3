// ٢٨/١٢ — عمود «من كام يوم» في قوائم الفواتير: العمر من تاريخ المستند
// بصيغة عربية مقروءة، والقديم (أكثر من ٣٠ يوم) يبان بلون خفيف في الشاشة.
import { describe, expect, it } from "vitest";

import { ageDaysAr, daysSince } from "../dates";

describe("daysSince — عمر المستند بالأيام", () => {
  it("يحسب الفرق من تاريخ اليوم", () => {
    expect(daysSince("2026-12-24", new Date(2026, 11, 28))).toBe(4);
    expect(daysSince("2026-12-16", new Date(2026, 11, 28))).toBe(12);
    expect(daysSince("2026-12-28", new Date(2026, 11, 28))).toBe(0);
  });

  it("تاريخ مستقبلي أو غائب لا يكسر الصف", () => {
    expect(daysSince("2027-01-02", new Date(2026, 11, 28))).toBe(-5);
    expect(daysSince(null)).toBeNull();
    expect(daysSince("مش تاريخ")).toBeNull();
  });
});

describe("ageDaysAr — صيغة العمر بالعربي", () => {
  it("يعرض اليوم/يوم/يومان/أيام/يوم كما يُقرأ", () => {
    expect(ageDaysAr(0)).toBe("اليوم");
    expect(ageDaysAr(1)).toBe("يوم");
    expect(ageDaysAr(2)).toBe("يومان");
    expect(ageDaysAr(4)).toBe("4 أيام");
    expect(ageDaysAr(10)).toBe("10 أيام");
    expect(ageDaysAr(12)).toBe("12 يوم");
    expect(ageDaysAr(45)).toBe("45 يوم");
  });

  it("بلا تاريخ: شرطة بدل رقم مخترع", () => {
    expect(ageDaysAr(null)).toBe("—");
  });
});
