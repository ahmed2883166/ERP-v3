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
  if (/this field is required/i.test(text)) return "هذا الحقل مطلوب.";
  if (/enter a valid|a valid (integer|number|date)/i.test(text)) return "أدخل قيمة صحيحة في هذا الحقل.";
  if (/already exists/i.test(text)) return "هذه القيمة موجودة بالفعل.";
  return text;
}
