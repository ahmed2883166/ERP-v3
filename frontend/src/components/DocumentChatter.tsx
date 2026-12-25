import { useCallback, useEffect, useMemo, useState } from "react";
import {
  apiGet,
  apiPost,
  type DocumentChatterEntry,
  type DocumentNoteEntry,
} from "../api";
import { fmtDateTimeDMY } from "../dates";
import { Button } from "./Button";

/**
 * سجل المستند بنمط chatter أودو: خط زمني تحت المستند نفسه.
 *
 * تابان: «السجل» (أحداث التدقيق الأحدث أولًا: من فعل، وماذا تغيّر بالقديم
 * والجديد) و«ملاحظة» (ملاحظات داخلية يكتبها من يعمل على المستند).
 *
 * الترجمة إلى عربي (اسم الحقل، واسم العميل بدل معرّفه، ونص الحالة) تتم في
 * الـAPI، فالواجهة تعرض ما يصلها كما هو ولا تعرف معرّفات.
 */
export function DocumentChatter({
  endpoint,
  title,
  defaultTab = "history",
}: {
  endpoint: string;
  title?: string;
  defaultTab?: "history" | "note";
}) {
  const [tab, setTab] = useState<"history" | "note">(defaultTab);
  const [entries, setEntries] = useState<DocumentChatterEntry[] | null>(null);
  const [historyFailed, setHistoryFailed] = useState(false);
  const [notes, setNotes] = useState<DocumentNoteEntry[] | null>(null);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const notesEndpoint = useMemo(
    () => endpoint.replace(/history\/?$/, "notes/"),
    [endpoint],
  );

  const loadHistory = useCallback(() => {
    let cancelled = false;
    setEntries(null);
    setHistoryFailed(false);
    apiGet<DocumentChatterEntry[]>(endpoint)
      .then((rows) => {
        // رد غير مصفوفة (خادم قديم أو مسار خطأ) لا يُسقِط صفحة المستند:
        // السجل اختياري، وتُعامَل الإجابة غير المتوقعة كسجل فارغ.
        if (!cancelled) setEntries(Array.isArray(rows) ? rows : []);
      })
      .catch(() => {
        // السجل اختياري: فشل تحميله لا يمنع عرض المستند، لكنه يُقال صراحةً
        // بدل أن يظهر المستند كأنه بلا أي حركة.
        if (!cancelled) {
          setEntries([]);
          setHistoryFailed(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [endpoint]);

  useEffect(() => loadHistory(), [loadHistory]);

  useEffect(() => {
    if (tab !== "note" || notes !== null) return;
    let cancelled = false;
    apiGet<DocumentNoteEntry[]>(notesEndpoint)
      .then((rows) => {
        if (!cancelled) setNotes(Array.isArray(rows) ? rows : []);
      })
      .catch(() => {
        if (!cancelled) setNotes([]);
      });
    return () => {
      cancelled = true;
    };
  }, [tab, notes, notesEndpoint]);

  const addNote = async () => {
    const body = draft.trim();
    if (!body || saving) return;
    setSaving(true);
    setError(null);
    try {
      const created = await apiPost<DocumentNoteEntry>(notesEndpoint, { body });
      setNotes((prev) => [created, ...(prev ?? [])]);
      setDraft("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ الملاحظة");
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="chatter" aria-label={title || "سجل المستند"}>
      <header className="chatter__head">
        {title ? <h4 className="sub-title">{title}</h4> : <span />}
        <div className="chatter__tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "history"}
            className={`chatter__tab${tab === "history" ? " is-active" : ""}`}
            onClick={() => setTab("history")}
          >
            السجل
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "note"}
            className={`chatter__tab${tab === "note" ? " is-active" : ""}`}
            onClick={() => setTab("note")}
          >
            ملاحظة
          </button>
        </div>
      </header>

      {tab === "history" ? (
        entries === null ? (
          <p className="muted">جارٍ تحميل السجل…</p>
        ) : entries.length === 0 ? (
          <p className="muted">
            {historyFailed
              ? "تعذّر تحميل السجل — أعد المحاولة لاحقًا."
              : "لا توجد أحداث مسجلة بعد."}
          </p>
        ) : (
          <ol className="chatter__list">
            {entries.map((entry) => (
              <li key={entry.id} className="chatter__item">
                <span className="chatter__avatar" aria-hidden="true">
                  {entry.user_initial || "؟"}
                </span>
                <div className="chatter__body">
                  <div className="chatter__row">
                    <strong className="chatter__user">{entry.user_name}</strong>
                    <span
                      className="chatter__time"
                      title={fmtDateTimeDMY(entry.created_at)}
                    >
                      {relativeTime(entry.created_at)}
                    </span>
                  </div>
                  <p className="chatter__text">
                    {entry.verb_label || entry.action_label || entry.action}
                  </p>
                  {entry.status && (
                    <div className="chatter__change">
                      <span className="chatter__field">الحالة</span>
                      <span className="chatter__values">
                        <del>{entry.status.from}</del> ←{" "}
                        <strong>{entry.status.to}</strong>
                      </span>
                    </div>
                  )}
                  {(entry.changes ?? []).map((change, index) => (
                    <div className="chatter__change" key={`${entry.id}-${index}`}>
                      <span className="chatter__field">
                        {change.label || change.field}
                      </span>
                      <span className="chatter__values">
                        <del>{change.old || "—"}</del> ←{" "}
                        <strong>{change.new || "—"}</strong>
                      </span>
                    </div>
                  ))}
                </div>
              </li>
            ))}
          </ol>
        )
      ) : (
        <div>
          <textarea
            className="chatter__input"
            rows={3}
            placeholder="اكتب ملاحظة داخلية تظهر لمن يفتح المستند…"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          <div className="chatter__actions">
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={saving || !draft.trim()}
              onClick={() => void addNote()}
            >
              {saving ? "جارٍ الحفظ…" : "إضافة ملاحظة"}
            </Button>
          </div>
          {error && <p className="text-danger">{error}</p>}
          {notes === null ? (
            <p className="muted">جارٍ تحميل الملاحظات…</p>
          ) : notes.length === 0 ? (
            <p className="muted">لا توجد ملاحظات على هذا المستند.</p>
          ) : (
            <ol className="chatter__list">
              {notes.map((note) => (
                <li key={note.id} className="chatter__item">
                  <span className="chatter__avatar" aria-hidden="true">
                    {note.user_initial || "؟"}
                  </span>
                  <div className="chatter__body">
                    <div className="chatter__row">
                      <strong className="chatter__user">{note.user_name}</strong>
                      <span
                        className="chatter__time"
                        title={fmtDateTimeDMY(note.created_at)}
                      >
                        {relativeTime(note.created_at)}
                      </span>
                    </div>
                    <p className="chatter__text chatter__note">{note.body}</p>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </section>
  );
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/**
 * وقت نسبي بالعربية («من ٣ دقايق») — التاريخ الكامل يظهر في tooltip السطر.
 * الأرقام لاتينية كبقية الشاشات، والفرق يُحسب من الآن لا من وقت التحميل.
 */
export function relativeTime(value: string, now: Date = new Date()): string {
  const then = new Date(value);
  if (Number.isNaN(then.getTime())) return fmtDateTimeDMY(value);
  const diff = now.getTime() - then.getTime();
  if (diff < MINUTE) return "الآن";
  if (diff < HOUR) {
    const minutes = Math.floor(diff / MINUTE);
    return minutes === 1 ? "من دقيقة" : minutes === 2 ? "من دقيقتين" : `من ${minutes} دقايق`;
  }
  if (diff < DAY) {
    const hours = Math.floor(diff / HOUR);
    return hours === 1 ? "من ساعة" : hours === 2 ? "من ساعتين" : `من ${hours} ساعات`;
  }
  const days = Math.floor(diff / DAY);
  if (days === 1) return "امبارح";
  if (days === 2) return "من يومين";
  if (days < 30) return `من ${days} يوم`;
  return fmtDateTimeDMY(value);
}
