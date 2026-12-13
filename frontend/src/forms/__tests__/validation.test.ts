import { describe, expect, it } from "vitest";
import { firstError, missingReason, requiredNumber, requiredText } from "../validation";

describe("validation helpers", () => {
  it("requiredText يقبل النص ويرفض الفراغ والمسافات", () => {
    expect(requiredText("بنك", "الحساب")).toBeNull();
    expect(requiredText("   ", "الحساب")).toBe("الحساب: مطلوب.");
    expect(requiredText(null, "الحساب")).toBe("الحساب: مطلوب.");
  });

  it("requiredNumber يتحقق من النطاق والعدد الصحيح والصفر", () => {
    expect(requiredNumber("12", "الشهر", { min: 1, max: 12, integer: true })).toBeNull();
    expect(requiredNumber("13", "الشهر", { min: 1, max: 12, integer: true })).toBe("الشهر: لازم يكون 12 أو أقل.");
    expect(requiredNumber("1.5", "الشهر", { integer: true })).toBe("الشهر: لازم يكون عدد صحيح.");
    expect(requiredNumber("0", "الرصيد")).toBe("الرصيد: لازم يكون أكبر من صفر.");
    expect(requiredNumber("0", "الرصيد", { allowZero: true })).toBeNull();
    expect(requiredNumber("abc", "الرصيد")).toBe("الرصيد: رقم غير صحيح.");
    expect(requiredNumber("", "الرصيد")).toBe("الرصيد: مطلوب.");
  });

  it("firstError يرجّع أول رسالة فقط", () => {
    expect(firstError(null, "ب", "ج")).toBe("ب");
    expect(firstError(null, null)).toBeNull();
  });

  it("missingReason يسمّي الحقول الناقصة", () => {
    expect(missingReason([{ label: "حساب البنك", ok: true }])).toBeNull();
    expect(
      missingReason([
        { label: "حساب البنك", ok: false },
        { label: "رصيد الكشف", ok: false },
      ]),
    ).toBe("لسه محتاج: حساب البنك، رصيد الكشف.");
  });
});
