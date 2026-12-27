// كارت القيد الموحّد: كل عملية لها أثر محاسبي يفتح قيدها من شاشتها.
//
// كان الطريق من المستند للقيد موجودًا في خمس شاشات فقط، والباقي يعرض رقم
// القيد كنص لا يُفتح أو لا يعرضه أصلًا. هذا المكوّن هو المكان الواحد:
// يقرأ قيدًا بمعرّفه (من حقل journal_entry في صف الجدول) أو قيود مصدر
// بعينه (source_type + source_id)، ويعرض الرقم والتاريخ والحالة والسطور
// ومدين/دائن، ومنه يُفتح القيد في اليومية أو المستند الأصلي.
//
// قاعدة أحمد (٢٧ ديسمبر ٢٠٢٦): القيد لا يُحذف؛ التصحيح بقيد عكسي. لذلك
// الكارت يعرض القيد العكسي أيضًا حين يوجد، ولا يعرض أي زرار حذف.
import { Link } from "react-router-dom";
import { apiGet, companyIdOf, fmtMoney, type Journal } from "../api";
import { useAuth } from "../auth";
import { fmtDateDMY } from "../dates";
import { journalTitle, journalTotals } from "../journalSources";
import { Button } from "./Button";
import { Card, DocumentStatusBadge, ErrorBox, Loading, useLoad } from "./ui";

export function JournalEntryCard({
  entryId,
  sourceType,
  sourceId,
  title = "القيد المحاسبي",
  onClose,
}: {
  /** قيد بمعرّفه — الطريق المباشر من صف يحمل journal_entry. */
  entryId?: number | null;
  /** أو قيود مصدر بعينه: نوع المصدر (أو أنواع مفصولة بفاصلة) ومعرّف المستند. */
  sourceType?: string | string[] | null;
  sourceId?: string | number | null;
  title?: string;
  onClose?: () => void;
}) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const sourceTypes = Array.isArray(sourceType)
    ? sourceType.join(",")
    : (sourceType ?? "");
  const hasTarget = Boolean(entryId) || Boolean(sourceTypes && sourceId);

  const entries = useLoad<Journal[]>(async () => {
    if (!hasTarget) return [];
    const company = companyId ? `company=${companyId}` : "";
    if (entryId) {
      const one = await apiGet<Journal | Journal[]>(
        `/accounting/journals/${entryId}/${company ? `?${company}` : ""}`,
      );
      // حماية شكل الرد: استجابة غير متوقعة (قائمة أو كائن بلا معرّف) كانت
      // تُعرض «قيد #undefined» — رقم وهمى يوهم بوجود قيد. الآن تُعامَل
      // كقيد غير موجود.
      const first = Array.isArray(one) ? one[0] : one;
      if (!first || typeof first !== "object" || typeof first.id !== "number") return [];
      return [first];
    }
    const params = [
      `source_type=${encodeURIComponent(sourceTypes)}`,
      `source_id=${encodeURIComponent(String(sourceId))}`,
      company,
    ]
      .filter(Boolean)
      .join("&");
    return apiGet<Journal[]>(`/accounting/journals/?${params}`);
  }, [entryId, sourceTypes, sourceId, companyId, hasTarget]);

  // الخادم يرجّع قائمة قيود؛ أي شكل آخر (كائن خطأ، صفحة، رد غير متوقع) كان
  // يكسر الشاشة عند `.map` — يُقرأ كـ«لا يوجد قيد» بدل ما يوقع المستند كله.
  const rows = Array.isArray(entries.data) ? entries.data : [];

  return (
    <Card
      title={
        <span className="row-actions" style={{ justifyContent: "space-between" }}>
          <span>{title}</span>
          {onClose && (
            <Button variant="outline-secondary" size="sm" onClick={onClose}>
              إغلاق
            </Button>
          )}
        </span>
      }
    >
      {!hasTarget ? (
        <p className="muted" style={{ margin: 0 }}>
          لا يوجد قيد مرتبط بهذا السجل.
        </p>
      ) : entries.loading ? (
        <Loading />
      ) : entries.error ? (
        <ErrorBox message={entries.error} />
      ) : rows.length === 0 ? (
        <p className="muted" style={{ margin: 0 }}>
          لا يوجد قيد محاسبي بعد — قد تكون العملية لم تُرحَّل، أو مسودة ملغاة.
        </p>
      ) : (
        rows.map((entry) => {
          const totals = journalTotals(entry.lines);
          return (
            <div key={entry.id} className="journal-card-entry" style={{ marginBottom: "0.75rem" }}>
              <div className="row-actions" style={{ justifyContent: "space-between", marginBottom: "0.35rem" }}>
                <span>
                  <strong>{journalTitle(entry)}</strong>{" "}
                  <span className="muted">· {fmtDateDMY(entry.entry_date)}</span>{" "}
                  <DocumentStatusBadge status={entry.status} />
                </span>
                <span className="row-actions">
                  <Link className="btn btn-outline-secondary btn-sm" to={`/accounting/journals?open=${entry.id}`}>
                    فتح في اليومية
                  </Link>
                  {entry.source_document_type && entry.source_id && (
                    <Link
                      className="btn btn-outline-secondary btn-sm"
                      to={`/documents/${entry.source_document_type}/${entry.source_id}`}
                    >
                      المستند الأصلي
                    </Link>
                  )}
                </span>
              </div>
              {entry.description && <p className="muted" style={{ margin: "0 0 0.35rem" }}>{entry.description}</p>}
              <div className="table-wrap">
                <table className="table table--dense">
                  <thead>
                    <tr>
                      <th>الحساب</th>
                      <th>البيان</th>
                      <th>مدين</th>
                      <th>دائن</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(entry.lines ?? []).map((line, index) => (
                      <tr key={`${entry.id}-${index}`}>
                        <td>
                          {line.account_code ? `${line.account_code} — ` : ""}
                          {line.account_name ?? ""}
                        </td>
                        <td>{line.description || "—"}</td>
                        <td className="num">{Number(line.debit) ? fmtMoney(line.debit) : "—"}</td>
                        <td className="num">{Number(line.credit) ? fmtMoney(line.credit) : "—"}</td>
                      </tr>
                    ))}
                    <tr>
                      <td colSpan={2}>
                        <strong>الإجمالي</strong>
                      </td>
                      <td className="num">
                        <strong>{fmtMoney(totals.debit)}</strong>
                      </td>
                      <td className="num">
                        <strong>{fmtMoney(totals.credit)}</strong>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              {!totals.balanced && (
                <p className="muted" style={{ margin: "0.35rem 0 0" }}>
                  القيد غير متوازن بفرق {fmtMoney(totals.difference)} — راجعه قبل أي إجراء.
                </p>
              )}
            </div>
          );
        })
      )}
    </Card>
  );
}

/**
 * رابط القيد المدمج في خلية موجودة (الحالة أو الرقم) — بدل عمود جديد.
 *
 * قاعدة أحمد (٢٧ ديسمبر ٢٠٢٦): «مفيش زحمة» — أعمدة أساسية بس، والباقي في
 * التفاصيل. فالجداول اللي عندها ٧ أعمدة أو أكتر ما بتاخدش عمود «القيد»
 * زيادة: الرابط الصغير ده بيقعد تحت الحالة، والكارت بيفتح القيد بسطوره.
 */
export function JournalInlineLink({
  onClick,
  number,
}: {
  onClick: () => void;
  number?: string | null;
}) {
  return (
    <button
      type="button"
      className="btn btn-link btn-sm p-0"
      style={{ fontSize: "0.75rem", textDecoration: "none" }}
      onClick={onClick}
      title="عرض القيد بسطوره"
    >
      {number ? `قيد ${number}` : "عرض القيد"}
    </button>
  );
}
