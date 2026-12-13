import { fmtDateDMY } from "../dates";

/**
 * رسالة تقرير فاضي: تذكر الفترة المطبّقة صراحة وتقترح توسيعها.
 *
 * تقرير يفتح على جدول فارغ بلا سبب مكتوب يجعل المستخدم يظن أن البرنامج
 * لا يعمل أو أن البيانات ضاعت، بينما السبب غالبًا فلتر الفترة الافتراضي
 * (الشهر الحالي). الرسالة تجعل السبب والخطوة التالية واضحين.
 */
export function ReportEmpty({
  from,
  to,
  hint,
}: {
  from?: string;
  to?: string;
  hint?: string;
}) {
  return (
    <div className="notice-box">
      <strong>لا توجد بيانات في الفترة المطبّقة</strong>
      {from && to ? (
        <> — من {fmtDateDMY(from)} إلى {fmtDateDMY(to)}.</>
      ) : (
        "."
      )}{" "}
      {hint ?? "جرّب توسيع الفترة أو تغيير الفلتر ثم اضغط «عرض»."}
    </div>
  );
}
