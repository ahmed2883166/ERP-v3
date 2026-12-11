// تواريخ محلية بصيغة YYYY-MM-DD.
//
// لا تُبنى هذه التواريخ من toISOString(): فتحويل منتصف الليل المحلي إلى UTC
// ينزلق بالتاريخ يومًا كاملًا في التوقيتات الموجبة مثل القاهرة (UTC+2)،
// فيصبح أول الشهر آخر يوم في الشهر السابق، واليوم الحالي أمسًا بين منتصف
// الليل والساعة الثانية صباحًا. تُبنى القيمة من سنة/شهر/يوم المحلية مباشرة.

export function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

/** التاريخ المحلي للحظة المعطاة (أو الآن) بصيغة YYYY-MM-DD. */
export function isoLocalDate(date: Date = new Date()): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
}

/** تاريخ اليوم المحلي بصيغة YYYY-MM-DD. */
export function todayISO(): string {
  return isoLocalDate();
}

/** أول يوم في الشهر المحلي الحالي (أو شهر اللحظة المعطاة) بصيغة YYYY-MM-DD. */
export function monthStartISO(now: Date = new Date()): string {
  return isoLocalDate(new Date(now.getFullYear(), now.getMonth(), 1));
}
