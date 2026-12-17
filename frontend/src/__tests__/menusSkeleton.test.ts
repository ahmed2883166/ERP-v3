// بند ٩٧ (الباقي) — تقرير ١٦ ديسمبر: الشريط الجانبي كان يرجع إلى الهيكل
// العظمي عند كل تحديث لكائن المستخدم، لأن أثر جلب القوائم يبدأ بـ
// setMenusLoaded(false) ويعتمد على `user`. الهيكل مطلوب عند تغيّر الشركة
// فقط (قوائمها مختلفة)؛ تحديث نفس الشركة يجري في الخلفية بلا وميض.
import { describe, expect, it } from "vitest";
import { shouldShowMenusSkeleton } from "../nav";

describe("shouldShowMenusSkeleton", () => {
  it("يظهر عند أول تحميل (لا شركة سابقة)", () => {
    expect(shouldShowMenusSkeleton(null, 3)).toBe(true);
  });

  it("لا يظهر عند تغيّر كائن المستخدم لنفس الشركة", () => {
    expect(shouldShowMenusSkeleton(3, 3)).toBe(false);
  });

  it("يظهر عند تبديل الشركة", () => {
    expect(shouldShowMenusSkeleton(3, 4)).toBe(true);
  });

  it("لا يظهر بلا شركة", () => {
    expect(shouldShowMenusSkeleton(3, null)).toBe(false);
    expect(shouldShowMenusSkeleton(null, null)).toBe(false);
  });
});
