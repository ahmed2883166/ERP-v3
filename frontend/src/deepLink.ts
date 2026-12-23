/**
 * قراءة فلتر من رابط الشاشة (?search=) عند أول تحميل.
 *
 * البحث العام (Ctrl+K) يفتح الشاشة الصح ومعها الفلتر؛ والقوائم تحتفظ
 * بحالة البحث الخاصة بها، فلا شيء يتغيّر بعد التحميل — الفلتر مجرد
 * قيمة ابتدائية. القيمة الفارغة لا تؤثر على أي شاشة تُفتح بلا رابط.
 */
export function searchParam(name = "search"): string {
  if (typeof window === "undefined") return "";
  return new URLSearchParams(window.location.search).get(name) ?? "";
}

export function oneOfParam<T extends string>(name: string, allowed: readonly T[], fallback: T): T {
  const value = searchParam(name);
  return (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
}
