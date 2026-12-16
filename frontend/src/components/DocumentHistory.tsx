import { useEffect, useState } from "react";
import { apiGet, type DocumentChatterEntry } from "../api";
import { fmtDateTimeDMY } from "../dates";

/**
 * سجل المستند في القوائم — نفس محتوى تاب «السجل» في `DocumentChatter` لكن
 * بلا تاب ملاحظة، لأنه يظهر داخل صف القائمة لا في شاشة المستند.
 *
 * الـAPI يرسل الحقل باسمه العربي وقيمته كنص مفهومة (اسم العميل لا معرّفه)،
 * فتعرض الواجهة ما وصلها. الشكل القديم (`details.changes`) يظل مقروءًا حتى
 * لا ينكسر عرض سجل قديم لم يُحدَّث.
 *
 * السجل اختياري: فشل تحميله لا يمنع بقية تفاصيل المستند، لكنه يُقال صراحةً.
 */
export function DocumentHistoryPanel({
  endpoint,
  title = "سجل المستند",
}: {
  endpoint: string;
  title?: string;
}) {
  const [entries, setEntries] = useState<DocumentChatterEntry[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setEntries(null);
    apiGet<DocumentChatterEntry[]>(endpoint)
      .then((rows) => {
        if (!cancelled) setEntries(rows);
      })
      .catch(() => {
        if (!cancelled) {
          setEntries([]);
          setLoadFailed(true);
        }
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
        <p className="muted">
          {loadFailed ? "تعذّر تحميل السجل — أعد المحاولة لاحقًا." : "لا توجد أحداث مسجلة بعد."}
        </p>
      ) : (
        <ul className="audit-changes">
          {entries.map((entry) => {
            const changes =
              entry.changes ??
              (entry as unknown as { details?: { changes?: typeof entry.changes } })
                .details?.changes ??
              [];
            return (
              <li key={entry.id}>
                {entry.action_label ?? entry.action} — {entry.user_name ?? "—"} —{" "}
                {fmtDateTimeDMY(entry.created_at)}
                {changes.length > 0 && (
                  <ul className="audit-changes">
                    {changes.map((change, index) => (
                      <li key={index}>
                        {change.label ?? change.field}: <del>{change.old || "—"}</del> ←{" "}
                        <strong>{change.new || "—"}</strong>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
