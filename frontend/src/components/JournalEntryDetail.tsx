// تفاصيل قيد اليومية — يُفتح بالضغط على صف في شاشة القيود أو بزرار «عرض».
//
// قبل هذا المكوّن كانت الشاشة تعرض الصفوف ولا تفتح منها شيئًا: القيد
// يُقرأ من التقارير فقط. هنا يُقرأ كما يُقرأ المستند: رقمه وتاريخه ومصدره
// وسطوره مدين/دائن وإجماليهما، ومنه يُفتح المستند الأصلي.
import { Link } from "react-router-dom";
import { apiGet, fmtMoney, type Journal } from "../api";
import { fmtDateDMY } from "../dates";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";
import { journalSourceText, journalTitle, journalTotals, sourceDocumentUrl } from "../journalSources";
import { Button } from "./Button";
import { PrintDocumentButton } from "./PrintDocumentButton";
import { Card, ErrorBox, Loading, useLoad } from "./ui";

export function JournalEntryDetail({
  id,
  companyId,
  onClose,
}: {
  id: number;
  companyId: number | null | undefined;
  onClose: () => void;
}) {
  // القيد يُقرأ من الخادم لا من الصف المحمّل: الرابط المباشر (?open=)
  // قد يفتح قيدًا خارج الصفحة المعروضة أو بعد فلتر.
  const entry = useLoad<Journal>(
    () => apiGet<Journal>(`/accounting/journals/${id}/${companyId ? `?company=${companyId}` : ""}`),
    [id, companyId],
  );
  const journal = entry.data;
  const totals = journalTotals(journal?.lines);
  const documentUrl = journal ? sourceDocumentUrl(journal) : null;
  // القيد اليدوي يُخزَّن بلا مصدر إطلاقًا: تسميته «قيد يدوي» ولا مستند له.
  const hasSource = Boolean(journal?.source_type || journal?.source_id);

  return (
    <Card title={journal ? journalTitle(journal) : "تفاصيل القيد"}>
      {entry.loading ? (
        <Loading />
      ) : entry.error ? (
        <ErrorBox message={entry.error} />
      ) : !journal ? (
        <ErrorBox message="القيد غير موجود أو خارج نطاق فرعك." />
      ) : (
        <>
          <div className="form-grid">
            <div className="field">
              <span>الرقم</span>
              <strong>{journal.number || `مسودة #${journal.id}`}</strong>
            </div>
            <div className="field">
              <span>التاريخ</span>
              <div>{fmtDateDMY(journal.entry_date)}</div>
            </div>
            <div className="field">
              <span>الحالة</span>
              <div>
                <span className="badge">{labelOf(DOCUMENT_STATUS_AR, journal.status)}</span>
              </div>
            </div>
            <div className="field">
              <span>المصدر</span>
              <div>
                {hasSource ? (
                  <>
                    <div className="small">{journalSourceText(journal)}</div>
                    {documentUrl ? (
                      <Link className="small" to={documentUrl} title="فتح المستند الأصلي">
                        فتح المستند
                      </Link>
                    ) : (
                      <span className="muted small">لا مستند لهذا المصدر</span>
                    )}
                  </>
                ) : (
                  <span className="muted">قيد يدوي — بلا مستند</span>
                )}
              </div>
            </div>
            <div className="field" style={{ gridColumn: "1 / -1" }}>
              <span>البيان</span>
              <div>{journal.description || "—"}</div>
            </div>
            {journal.currency_code && Number(journal.exchange_rate ?? 1) !== 1 && (
              <div className="field">
                <span>العملة</span>
                <div className="small">
                  {journal.currency_code} (سعر {journal.exchange_rate})
                </div>
              </div>
            )}
          </div>

          <h3 className="sub-title">بنود القيد</h3>
          <div className="table-wrap">
            <table className="table table--dense">
              <thead>
                <tr>
                  <th style={{ width: "2.5rem" }}>#</th>
                  <th>الحساب</th>
                  <th className="num">مدين</th>
                  <th className="num">دائن</th>
                  <th>البيان</th>
                </tr>
              </thead>
              <tbody>
                {(journal.lines ?? []).map((line, index) => (
                  <tr key={index}>
                    <td>{index + 1}</td>
                    <td>
                      {line.account_code ? `${line.account_code} — ` : ""}
                      {line.account_name ?? line.account ?? "—"}
                      {/* مركز التكلفة سطر ثانوي تحت الحساب بدل عمود زايد. */}
                      {(line.cost_center_name ?? line.cost_center_code) && (
                        <div className="muted small">
                          مركز التكلفة: {line.cost_center_name ?? line.cost_center_code}
                        </div>
                      )}
                    </td>
                    <td className="num">{Number(line.debit ?? 0) ? fmtMoney(line.debit) : "—"}</td>
                    <td className="num">{Number(line.credit ?? 0) ? fmtMoney(line.credit) : "—"}</td>
                    <td>{line.description || "—"}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td colSpan={2}>الإجمالي</td>
                  <td className="num total">{fmtMoney(totals.debit)}</td>
                  <td className="num total">{fmtMoney(totals.credit)}</td>
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>
          <div className={`balance-bar ${totals.balanced ? "balanced" : "unbalanced"}`}>
            مجموع المدين: {fmtMoney(totals.debit)} — مجموع الدائن: {fmtMoney(totals.credit)} —{" "}
            {totals.balanced ? "القيد متوازن ✓" : `القيد غير متوازن (فرق ${fmtMoney(totals.difference)})`}
          </div>
          <div className="form-actions">
            {/* ورقة القيد المطبوعة: نفس مسار الطباعة الموحّد (printing/documents). */}
            <PrintDocumentButton docType="journal_entry" id={journal.id} />
            <Button variant="outline-secondary" type="button" onClick={onClose}>
              إغلاق
            </Button>
          </div>
        </>
      )}
    </Card>
  );
}
