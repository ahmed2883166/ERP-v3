// صيغة التاريخ الطويلة بالعربية للطباعة الرسمية فقط: «13 ديسمبر 2026».
//
// الشاشات تبقى على الأرقام dd/mm/yyyy (dates.ts)، وهذا الملف للورق المطبوع
// من التقارير الرسمية: الميزانية العمومية، قائمة الدخل، كشوف الحساب،
// دفتر الأستاذ. لا يُستخدم في الجداول على الشاشة.

const MONTHS_AR = [
  "يناير",
  "فبراير",
  "مارس",
  "أبريل",
  "مايو",
  "يونيو",
  "يوليو",
  "أغسطس",
  "سبتمبر",
  "أكتوبر",
  "نوفمبر",
  "ديسمبر",
];

/** 2026-12-13 ← «13 ديسمبر 2026»؛ والفارغ «—»، وغير التاريخ يُعاد كما هو. */
export function fmtDateArLong(value: string | null | undefined): string {
  if (!value) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
  if (!match) return String(value);
  const year = match[1];
  const month = MONTHS_AR[Number(match[2]) - 1];
  const day = String(Number(match[3]));
  if (!month) return String(value);
  return `${day} ${month} ${year}`;
}

/** فترة مطبوعة: «من 1 ديسمبر 2026 إلى 31 ديسمبر 2026». */
export function fmtPeriodArLong(
  from: string | null | undefined,
  to: string | null | undefined,
): string {
  // «من … إلى …» بدل سهم «←»: السهم مع الأرقام العربية يُعكس بصريًا
  // فيُقرأ المدى من الآخر للأول على الورق المطبوع.
  return `من ${fmtDateArLong(from)} إلى ${fmtDateArLong(to)}`;
}
