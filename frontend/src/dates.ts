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

/**
 * صيغة العرض الموحّدة للتاريخ في الجداول والتقارير: DD/MM/YYYY.
 * التاريخ يصل من الـAPI بصيغة YYYY-MM-DD، والقيمة غير الصالحة تُعاد كما هي،
 * والفارغ يُعرض شرطة. لا تُستخدم في حقول الإدخال (native date input).
 */
export function fmtDateDMY(value: string | null | undefined): string {
  if (!value) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
  if (!match) return String(value);
  return `${match[3]}/${match[2]}/${match[1]}`;
}

/**
 * تاريخ ووقت بصيغة DD/MM/YYYY HH:MM بأرقام لاتينية.
 * تُستخدم بدل toLocaleString("ar-EG") الذي يطبع أرقامًا هندية.
 */
export function fmtDateTimeDMY(value: string | null | undefined): string {
  if (!value) return "—";
  const raw = String(value);
  const match = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(raw);
  if (!match) return fmtDateDMY(raw);
  return `${match[3]}/${match[2]}/${match[1]} ${match[4]}:${match[5]}`;
}
