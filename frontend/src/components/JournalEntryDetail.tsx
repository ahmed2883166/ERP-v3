// تفاصيل قيد اليومية — يُفتح بالضغط على صف في شاشة القيود أو بزرار «عرض».
//
// قبل هذا المكوّن كانت الشاشة تعرض الصفوف ولا تفتح منها شيئًا: القيد
// يُقرأ من التقارير فقط. هنا يُقرأ كما يُقرأ المستند: رقمه وتاريخه ومصدره
// وسطوره مدين/دائن وإجماليهما، ومنه يُفتح المستند الأصلي.
import { Link } from "react-router-dom";
import { apiGet, fmtMoney, type Journal } from "../api";
import { fmtDateDMY } from "../dates";
import { Card, DataTable, DocumentStatusBadge, ErrorBox, Loading, useLoad } from "./ui";
import { journalSourceText, journalTitle, journalTotals, sourceDocumentUrl } from "../journalSources";
import { Button } from "./Button";
import { PrintDocumentButton } from "./PrintDocumentButton";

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
                <DocumentStatusBadge status={journal.status} />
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
            {journal.partner_name && (
              <div className="field">
                <span>الطرف</span>
                <div>{journal.partner_name}</div>
              </div>
            )}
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
          <DataTable
            columns={[
                { key: "line_number", header: "#", numeric: true, render: (line) => line.line_number },
              {
                key: "account",
                header: "الحساب",
                emphasis: "name",
                render: (line) => `${line.account_code ? `${line.account_code} — ` : ""}${line.account_name ?? line.account ?? "—"}`,
                // السطر يحمل طرفه (عميل/مورّد) ومركز تكلفته: يُعرضان
                // سطرًا ثانيًا تحت الحساب، فلا عمود جديد يضيق الجدول.
                secondary: (line) =>
                  [
                    line.partner_name ? `الطرف: ${line.partner_name}` : "",
                    line.cost_center_name || line.cost_center_code
                      ? `مركز التكلفة: ${line.cost_center_name ?? line.cost_center_code}`
                      : "",
                  ]
                    .filter(Boolean)
                    .join(" · "),
              },
              {
                key: "debit",
                header: "مدين",
                numeric: true,
                render: (line) => Number(line.debit ?? 0) ? fmtMoney(line.debit) : "—",
              },
              {
                key: "credit",
                header: "دائن",
                numeric: true,
                render: (line) => Number(line.credit ?? 0) ? fmtMoney(line.credit) : "—",
              },
              { key: "description", header: "البيان", text: true, render: (line) => line.description || "—" },
            ]}
            rows={(journal.lines ?? []).map((line, index) => ({ ...line, line_number: index + 1 }))}
            rowKey={(_line, index) => `${journal.id}-${index}`}
            tableClassName="table--dense table--mobile-cards"
            searchable={false}
            footer={
              <tr>
                <td colSpan={2}>الإجمالي</td>
                <td className="num total">{fmtMoney(totals.debit)}</td>
                <td className="num total">{fmtMoney(totals.credit)}</td>
                <td />
              </tr>
            }
          />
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
