import { useEffect, useState } from "react";
import { apiGet, type DocumentChatterEntry } from "../api";
import { DocumentHistoryTable } from "./DocumentHistoryTable";

/**
 * سجل المستند في القوائم — نفس محتوى تاب «السجل» في `DocumentChatter` لكن
 * بلا تاب ملاحظة، لأنه يظهر داخل صف القائمة لا في شاشة المستند.
 *
 * العرض جدول سطر-لكل-عملية (التاريخ · العملية · المستخدم · التفاصيل):
 * الـAPI يرسل اسم الحقل بالعربي وقيمته كنص مفهومة (اسم العميل لا معرّفه)،
 * فتعرض الواجهة ما وصلها بلا معرّفات خام.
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
    setLoadFailed(false);
    apiGet<DocumentChatterEntry[]>(endpoint)
      .then((rows) => {
        if (!cancelled) setEntries(Array.isArray(rows) ? rows : []);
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
      ) : (
        <DocumentHistoryTable
          entries={entries}
          emptyText={
            loadFailed ? "تعذّر تحميل السجل — أعد المحاولة لاحقًا." : "لا توجد أحداث مسجلة بعد."
          }
        />
      )}
    </div>
  );
}
