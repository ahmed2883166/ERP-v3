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

/** آخر يوم في الشهر المحلي الحالي (أو شهر اللحظة المعطاة) بصيغة YYYY-MM-DD. */
export function monthEndISO(now: Date = new Date()): string {
  // اليوم صفر من الشهر التالي = آخر يوم في الشهر المطلوب (بلا طرح أيام).
  return isoLocalDate(new Date(now.getFullYear(), now.getMonth() + 1, 0));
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

/** عدد الأيام من تاريخ (YYYY-MM-DD) لحد اليوم — موجب = ماضٍ، سالب = مستقبل. */
export function daysSince(value: string | null | undefined, today = new Date()): number | null {
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
  if (!match) return null;
  const from = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const to = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((to - from) / 86400000);
}

/**
 * عمر المستند بالعربي كما يُقرأ: «اليوم» · «يوم» · «يومان» · «٤ أيام» · «١٢ يوم».
 * عمود «من كام يوم» في القوائم — الرقم وحده بلا صيغة يبقى غامضًا.
 */
export function ageDaysAr(days: number | null): string {
  if (days == null) return "—";
  if (days <= 0) return "اليوم";
  if (days === 1) return "يوم";
  if (days === 2) return "يومان";
  if (days <= 10) return `${days} أيام`;
  return `${days} يوم`;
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

/** ساعة:دقيقة بصيغة 24 ساعة من نص كتبه المستخدم، أو null لو مش وقتًا صحيحًا. */
export function parseTimeInput(raw: string | null | undefined): string | null {
  const text = toLatinDigits(String(raw ?? ""))
    .replace(/[\u200c-\u200f\u061c]/g, "")
    .replace(/\s+/g, "")
    .trim();
  if (!text) return null;
  let hour: number;
  let minute: number;
  let match = /^(\d{1,2}):(\d{1,2})$/.exec(text);
  if (match) {
    hour = Number(match[1]);
    minute = Number(match[2]);
  } else if ((match = /^(\d{3,4})$/.exec(text))) {
    hour = Number(text.slice(0, text.length - 2));
    minute = Number(text.slice(-2));
  } else {
    return null;
  }
  if (hour > 23 || minute > 59) return null;
  return `${pad2(hour)}:${pad2(minute)}`;
}

/** وقت (HH:MM) بصيغة العرض نفسها، والفارغ يبقى "". */
export function isoToTimeInput(value: string | null | undefined): string {
  const parsed = parseTimeInput(value);
  return parsed ?? "";
}

/**
 * تاريخ ووقت ISO (YYYY-MM-DDTHH:MM كما يرسله الـAPI) بصيغة العرض
 * DD/MM/YYYY HH:MM — وهي صيغة خانة الإدخال نفسها. الفارغ يبقى "".
 */
export function isoToDMYTimeInput(value: string | null | undefined): string {
  const parsed = parseDateTimeInput(value);
  if (!parsed) return "";
  const date = fmtDateDMY(parsed.slice(0, 10));
  return `${date} ${parsed.slice(11, 16)}`;
}

/**
 * يقرأ ما كُتب في خانة التاريخ والوقت ويرجع YYYY-MM-DDTHH:MM، أو null لما
 * ليس تاريخًا ووقتًا صحيحين. يقبل: «29/12/2026 14:30» · «29-12-2026 2:30» ·
 * «29/12/2026 1430» · «29/12/2026» (منتصف الليل) · ولصق ISO مباشرة.
 */
export function parseDateTimeInput(raw: string | null | undefined): string | null {
  const text = toLatinDigits(String(raw ?? ""))
    .replace(/[\u200c-\u200f\u061c]/g, "")
    .trim();
  if (!text) return null;
  const iso = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{1,2}):(\d{1,2})/.exec(text);
  if (iso) {
    const time = parseTimeInput(`${iso[4]}:${iso[5]}`);
    if (!time) return null;
    return `${iso[1]}-${iso[2]}-${iso[3]}T${time}`;
  }
  const parts = text.split(/\s+/);
  const date = parseDateInput(parts[0]);
  if (!date) return null;
  if (parts.length === 1) return `${date}T00:00`;
  const time = parseTimeInput(parts[1]);
  if (!time) return null;
  return `${date}T${time}`;
}

/** الأرقام الهندية/الفارسية → لاتينية. المستخدم قد يكتب ١٥/١٢/٢٠٢٦ بلوحة عربية. */
export function toLatinDigits(value: string): string {
  return String(value ?? "").replace(/[٠-٩۰-۹]/g, (digit) => {
    const code = digit.charCodeAt(0);
    const base = code >= 0x06f0 ? 0x06f0 : 0x0660;
    return String(code - base);
  });
}

/** تاريخ ISO (YYYY-MM-DD) بصيغة خانة الإدخال DD/MM/YYYY، والفارغ يبقى "". */
export function isoToDMYInput(value: string | null | undefined): string {
  if (!value) return "";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
  if (!match) return "";
  return `${match[3]}/${match[2]}/${match[1]}`;
}

/**
 * يقرأ ما كُتب في خانة التاريخ ويرجع ISO (YYYY-MM-DD)، أو null لما ليس تاريخًا.
 * يقبل: 15/12/2026 — 15-12-2026 — 15.12.2026 — 5/12/2026 — 15/12/26 —
 * 15122026 — 2026-12-15، وأرقامًا هندية. ويرفض ما ليس تاريخًا حقيقيًا
 * (31/02/2026) بدل أن يزحف به إلى الشهر التالي.
 */
export function parseDateInput(raw: string | null | undefined): string | null {
  const text = toLatinDigits(String(raw ?? ""))
    .replace(/[\u200c-\u200f\u061c]/g, "")
    .trim();
  if (!text) return null;
  let year: number;
  let month: number;
  let day: number;
  let match = /^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/.exec(text);
  if (match) {
    year = Number(match[1]);
    month = Number(match[2]);
    day = Number(match[3]);
  } else if ((match = /^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$/.exec(text))) {
    day = Number(match[1]);
    month = Number(match[2]);
    year = Number(match[3]);
  } else if ((match = /^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2})$/.exec(text))) {
    day = Number(match[1]);
    month = Number(match[2]);
    year = 2000 + Number(match[3]);
  } else if ((match = /^(\d{2})(\d{2})(\d{4})$/.exec(text))) {
    day = Number(match[1]);
    month = Number(match[2]);
    year = Number(match[3]);
  } else {
    return null;
  }
  if (year < 1900 || year > 2199 || month < 1 || month > 12) return null;
  if (day < 1 || day > 31) return null;
  const probe = new Date(year, month - 1, day);
  if (
    probe.getFullYear() !== year ||
    probe.getMonth() !== month - 1 ||
    probe.getDate() !== day
  ) {
    return null;
  }
  return `${year}-${pad2(month)}-${pad2(day)}`;
}
