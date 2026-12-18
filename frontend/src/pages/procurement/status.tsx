// شارة حالة موحّدة لمستندات المشتريات: بدل ما كل شاشة تطبع الحالة نصًا
// عاديًا (بحجم الخط نفسه) نستعمل نفس شارة البرنامج (StatusBadge) بنفس
// ألوان الدلالة: رمادي = مسودة، كهرماني = تحت الإجراء، أزرق = مرحّل/محوّل،
// أخضر = منتهٍ بالخير، أحمر = ملغي/مرفوض.
// المصدر الواحد للتسمية العربية هو PROC_STATUS_AR في ./api حتى لا تختلف
// التسمية بين الشاشات.
import { StatusBadge } from "../../components/ui";
import { DOCUMENT_STATUS_AR, labelOf } from "../../labels";
import { PROC_STATUS_AR } from "./api";

type Tone = "grey" | "amber" | "green" | "red" | "blue";

const TONES: Record<string, Tone> = {
  DRAFT: "grey",
  SUBMITTED: "amber",
  REVIEW: "amber",
  COUNTING: "blue",
  SENT: "amber",
  DRAFTED: "grey",
  REVIEWED: "amber",
  PENDING_APPROVAL: "amber",
  APPROVED: "green",
  ACCEPTED: "green",
  CONFIRMED: "green",
  RECEIVED: "green",
  POSTED: "blue",
  CONVERTED: "blue",
  INVOICED: "blue",
  OPEN: "blue",
  PARTIAL: "amber",
  REVERSED: "grey",
  CLOSED: "grey",
  CANCELLED: "red",
  REJECTED: "red",
};

/** حالة مستند مشتريات كشارة. القيمة غير المعروفة تُعرض بتسميتها العربية إن وُجدت. */
export function ProcStatusBadge({ status }: { status?: string | null }) {
  if (!status) return <>—</>;
  const key = String(status).toUpperCase();
  return <StatusBadge tone={TONES[key] ?? "grey"}>{PROC_STATUS_AR[key] ?? status}</StatusBadge>;
}

/** شارة حالة عامة لمستندات المخزون/المبيعات: نفس النص العربي القديم
 *  (يمرَّر label) ونضيف عليه شكل الشارة فقط، فلا يتغيّر كلام الشاشة. */
export function DocStatusBadge({
  status,
  label,
}: {
  status?: string | null;
  label?: string;
}) {
  if (!status) return <>—</>;
  const key = String(status).toUpperCase();
  return (
    <StatusBadge tone={TONES[key] ?? "grey"}>
      {label ?? PROC_STATUS_AR[key] ?? labelOf(DOCUMENT_STATUS_AR, key)}
    </StatusBadge>
  );
}
