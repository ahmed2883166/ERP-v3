import { useEffect, useState } from "react";
import { apiGet, type AuditLogEntry } from "../api";
import { fmtDateTimeDMY } from "../dates";

/**
 * سجل حياة المستند — نفس شكل «سجل الفاتورة» في شاشة فواتير البيع:
 * العملية — المستخدم — التاريخ، وتحتها التعديلات بالقديم والجديد.
 *
 * السجل اختياري: فشل تحميله لا يمنع بقية تفاصيل المستند (نفس سلوك
 * سجل الفاتورة)، والتحميل يبدأ عند ظهور البانل فقط.
 */
export function DocumentHistoryPanel({
  endpoint,
  title = "سجل المستند",
}: {
  endpoint: string;
  title?: string;
}) {
  const [entries, setEntries] = useState<AuditLogEntry[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    setEntries(null);
    apiGet<AuditLogEntry[]>(endpoint)
      .then((rows) => {
        if (!cancelled) setEntries(rows);
      })
      .catch(() => {
        // السجل اختياري — يبقى المستند معروضًا بلا خط زمني عند فشل التحميل.
        if (!cancelled) setEntries([]);
      });
    return () => {
      cancelled = true;
    };
  }, [endpoint]);

  return (
    <div>
      <h4 className="sub-title">{title}</h4>
      {entries === null ? (
        <p className="muted">جارٍ تحميل السجل…</p>
      ) : entries.length === 0 ? (
        <p className="muted">لا توجد أحداث مسجلة بعد.</p>
      ) : (
        <ul className="audit-changes">
          {entries.map((entry) => (
            <li key={entry.id}>
              {entry.action_label ?? entry.action} — {entry.user_name ?? "—"} —{" "}
              {fmtDateTimeDMY(entry.created_at)}
              {Array.isArray(entry.details?.changes) &&
                entry.details.changes.length > 0 && (
                  <ul className="audit-changes">
                    {entry.details.changes.map((c, i) => (
                      <li key={i}>
                        {c.field}: <del>{c.old || "—"}</del> ←{" "}
                        <strong>{c.new || "—"}</strong>
                      </li>
                    ))}
                  </ul>
                )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
