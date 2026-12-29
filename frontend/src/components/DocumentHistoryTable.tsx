import { useState } from "react";

import { fmtMoney, type DocumentChatterEntry } from "../api";
import { fmtDateTimeDMY } from "../dates";

/**
 * سجل المستند كجدول: **عملية واحدة = سطر واحد**.
 *
 * الأعمدة: التاريخ · العملية · المستخدم · التفاصيل. كانت الأحداث تُعرض
 * كخط زمني متفرّع (شارة مستخدم + سطر عملية + سطر لكل حقل تغيّر)، فالعملية
 * الواحدة تاخد ٣-٤ سطور و«رقم قيد العكس» ما كانش ظاهر أصلًا. الآن كل
 * حركة سطر واحد، والتفاصيل الطويلة تتقصّر بسطر واحد وتُفتح بالضغط عليها
 * (أو تُقرأ كاملة في التلميح) من غير ما الصف نفسه يتفتح.
 */

/** حالات المستند بالعربي — الواجهة ما تعرضش كودًا خامًا مهما بعت السيرفر.
 *
 * كان «REVERSED ← APPROVED» يظهر حرفيًا في سطر العكس (ومع اتجاه RTL كان
 * يبان مقلوبًا كذلك). الخريطة تغطي حالات المستندات الشائعة، وأي كود جديد
 * يتحوّل لصيغة مقروءة بمسافات بدل الشرطات — لا كود خام.
 */
const STATUS_LABELS: Record<string, string> = {
  DRAFT: "مسودة",
  APPROVED: "معتمدة",
  REVERSED: "معكوسة",
  POSTED: "مرحّلة",
  CANCELLED: "ملغاة",
  CANCELED: "ملغاة",
  PAID: "مدفوعة",
  PARTIAL: "مسدد جزئياً",
  PARTIALLY_PAID: "مسدد جزئياً",
  CLOSED: "مقفلة",
  OPEN: "مفتوحة",
  PENDING: "معلّقة",
  PENDING_APPROVAL: "بانتظار الاعتماد",
  REJECTED: "مرفوضة",
  SUBMITTED: "مُرسلة",
  VOID: "ملغاة",
  RECEIVED: "مستلمة",
  ISSUED: "صادرة",
  UNDER_COLLECTION: "تحت التحصيل",
  DUE: "مستحقة",
  BOUNCED: "مرتجعة",
};

function isLatinCode(value: string): boolean {
  return /^[A-Za-z0-9_\- ]+$/.test(value);
}

export function statusLabel(value: string | null | undefined): string {
  const raw = (value ?? "").trim();
  if (!raw) return "—";
  // عربي أصلًا (بعض الـAPIs تبعت الاسم العربي): يُعرض كما هو.
  if (!isLatinCode(raw)) return raw;
  const key = raw.toUpperCase().replace(/[\s-]+/g, "_");
  const known = STATUS_LABELS[key];
  if (known) return known;
  // كود غير معروف: صيغة مقروءة بدل الكود الخام.
  const spaced = raw.replace(/[_-]+/g, " ").trim().toLowerCase();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

/** رقم صافي؟ يُنسَّق بفواصل الآلاف مثل بقية الشاشات. */
function fmtValue(value: string): string {
  const raw = value.trim();
  if (!raw) return "—";
  return /^-?\d+(\.\d+)?$/.test(raw) ? fmtMoney(raw) : raw;
}

export function historyDetailsText(entry: DocumentChatterEntry): string {
  const details = (entry.details ?? {}) as Record<string, unknown>;
  const parts: string[] = [];
  const journal = typeof details.journal_number === "string" ? details.journal_number.trim() : "";
  // رقم القيد أولًا: هو ما يدوّر عليه المحاسب في سطر العكس.
  if (journal) parts.push(`قيد ${journal}`);
  const status = entry.status;
  if (status && (status.from || status.to)) {
    // القديم ← الجديد (القديم أولًا كما يُقرأ من اليمين).
    parts.push(`الحالة: ${statusLabel(status.from)} ← ${statusLabel(status.to)}`);
  }
  for (const change of entry.changes ?? []) {
    parts.push(`${change.label || change.field}: ${fmtValue(change.old ?? "")} ← ${fmtValue(change.new ?? "")}`);
  }
  const reason = typeof details.reason === "string" ? details.reason.trim() : "";
  if (reason) parts.push(`السبب: ${reason}`);
  const total = typeof details.total === "string" ? details.total.trim() : "";
  if (total && parts.length === 0) parts.push(`الإجمالي: ${fmtValue(total)}`);
  return parts.join(" · ");
}

export function DocumentHistoryTable({
  entries,
  emptyText = "لا توجد أحداث مسجلة بعد.",
}: {
  entries: DocumentChatterEntry[];
  emptyText?: string;
}) {
  // سطر مفتوح واحد في المرة: التفاصيل تتوسّع داخل خليتها لا في صف جديد.
  const [openId, setOpenId] = useState<number | null>(null);
  if (entries.length === 0) return <p className="muted">{emptyText}</p>;
  return (
    <table className="table table-dense table--mobile-cards history-table">
      <thead>
        <tr>
          <th scope="col" style={{ width: "11rem" }}>
            التاريخ
          </th>
          <th scope="col" style={{ width: "8rem" }}>
            العملية
          </th>
          <th scope="col" style={{ width: "10rem" }}>
            المستخدم
          </th>
          <th scope="col">التفاصيل</th>
        </tr>
      </thead>
      <tbody>
        {entries.map((entry) => {
          const text = historyDetailsText(entry);
          const expanded = openId === entry.id;
          return (
            <tr key={entry.id}>
              <td data-mobile-label="التاريخ" className="nowrap">
                {fmtDateTimeDMY(entry.created_at)}
              </td>
              <td data-mobile-label="العملية" className="nowrap">
                {entry.verb_label || entry.action_label || entry.action}
              </td>
              <td data-mobile-label="المستخدم" className="nowrap">
                {entry.user_name || "—"}
              </td>
              <td data-mobile-label="التفاصيل">
                <button
                  type="button"
                  className={`history-details${expanded ? " is-open" : ""}`}
                  title={text || undefined}
                  aria-expanded={expanded}
                  onClick={() => setOpenId(expanded ? null : entry.id)}
                >
                  {text || "—"}
                </button>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
