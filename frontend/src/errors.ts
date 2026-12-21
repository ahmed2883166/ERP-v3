// رسائل الخطأ كما يراها المستخدم — وحدة مستقلة عن عميل الـAPI حتى تستوردها
// الشاشات والمكونات بلا سحب api.ts كله (والاختبارات التي تستبدل api.ts لا تحتاج
// تعريفها في كل mock).

/**
 * رسالة خطأ واحدة مفهومة لكل الشاشات (الرسائل الإنجليزية التقنية كانت تصل
 * للمستخدم كما هي: Failed to fetch، أو «خطأ 401» في كل شاشة بعد انتهاء
 * الجلسة بلا رجوع للدخول).
 * النص العربي القادم من الخادم يمر كما هو — الترجمة للأشكال التقنية فقط.
 */
export function humanizeError(message: string | null | undefined): string {
  const text = String(message ?? "").trim();
  if (!text) return "حدث خطأ غير متوقع — أعد المحاولة.";
  if (/failed to fetch|networkerror|load failed|network request failed/i.test(text))
    return "تعذّر الاتصال بالخادم — تحقق من الشبكة ثم أعد المحاولة.";
  if (/^خطأ 401$|unauthorized|not authenticated|authentication credentials/i.test(text))
    return "انتهت الجلسة — سجّل الدخول من جديد.";
  if (/^خطأ 403$|forbidden|permission denied/i.test(text))
    return "لا تملك صلاحية هذا الإجراء.";
  if (/^خطأ 404$|not found/i.test(text)) return "العنصر غير موجود أو حُذف.";
  if (/^خطأ 5\d\d$|internal server error|server error/i.test(text))
    return "خطأ في الخادم — أعد المحاولة، وإن تكرر أبلغ مدير النظام.";
  if (text.includes("[object Object]")) return "تعذّر تنفيذ العملية — أعد المحاولة.";
  // رسائل DRF/المتصفح الإنجليزية الشائعة (دفعة ٤): كانت تصل خامًا لأي
  // شاشة تعرض err.message مباشرة. النص العربي من الخادم يمر كما هو.
  if (/this field is required/i.test(text)) return "هذا الحقل مطلوب.";
  if (/this field may not be (blank|null)/i.test(text)) return "هذا الحقل لا يجوز أن يكون فارغًا.";
  if (/enter a valid|a valid (integer|number|date|email|url|choice)/i.test(text))
    return "أدخل قيمة صحيحة في هذا الحقل.";
  if (/already exists|must be unique|unique constraint/i.test(text))
    return "هذه القيمة موجودة بالفعل — لا يجوز تكرارها.";
  if (/ensure this value is (greater|less) than or equal/i.test(text))
    return "القيمة خارج الحد المسموح لهذا الحقل.";
  if (/ensure this field has no more than \d+ characters/i.test(text))
    return "النص أطول من الحد المسموح لهذا الحقل.";
  if (/date has wrong format|datetime has wrong format/i.test(text))
    return "صيغة التاريخ غير صحيحة.";
  if (/invalid pk|object does not exist|does not exist/i.test(text))
    return "العنصر المختار غير موجود أو حُذف.";
  if (/request was throttled|too many requests/i.test(text))
    return "طلبات كثيرة في وقت قصير — انتظر قليلًا ثم أعد المحاولة.";
  if (/^خطأ 400$|bad request/i.test(text)) return "بيانات غير صحيحة — راجع الحقول ثم أعد المحاولة.";
  if (/^خطأ 409$|conflict/i.test(text)) return "تعارض مع الحالة الحالية — حدّث الصفحة ثم أعد المحاولة.";
  // كود خام وحده (snake_case) لا يعني شيئًا للمستخدم.
  if (/^[a-z][a-z0-9_]*$/.test(text)) return "تعذّر تنفيذ العملية — أعد المحاولة.";
  return text;
}
