// صفحة المستند الأصلي — يفتحها رقم المستند في شاشة قيود اليومية.
//
// الورقة تُبنى في الخادم (printing/documents.py) بنفس مسار معاينة الطباعة،
// فالمستند هنا هو نفسه الذي يُطبع: الترويسة والبنود والإجماليات والمبلغ
// بالحروف. لا نسخة ثانية من بيانات المستند في الواجهة.
//
// وفيها الربط العكسي: من المستند إلى القيد/القيود التي وُلّدت منه — كانت
// العلاقة في اتجاه واحد (القيد يعرف مستنده، والمستند لا يعرف قيده).
import { Link, useNavigate, useParams } from "react-router-dom";
import { apiGet, companyIdOf } from "../api";
import { useAuth } from "../auth";
import { fmtDateDMY } from "../dates";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import {
  PRINT_DOC_TYPE_LABELS,
  PrintPreview,
  type PrintDocType,
  type PrintDocument,
} from "../components/PrintPreview";

interface SourceJournalEntry {
  id: number;
  number: string;
  entry_date: string;
  status: string;
  source_type: string;
  source_label: string;
}

/** قيود هذا المستند — من نوع ورقة الطباعة نفسه عبر الخادم. */
function SourceDocumentJournals({
  docType,
  id,
  companyId,
}: {
  docType: string;
  id: string;
  companyId: number | null | undefined;
}) {
  const related = useLoad<{ entries: SourceJournalEntry[] }>(
    () =>
      apiGet<{ entries: SourceJournalEntry[] }>(
        `/accounting/journals/for-document/?doc_type=${encodeURIComponent(docType)}&doc_id=${encodeURIComponent(id)}${companyId ? `&company=${companyId}` : ""}`,
      ),
    [docType, id, companyId],
  );
  const entries = related.data?.entries ?? [];
  return (
    <div style={{ marginBottom: "0.75rem" }}>
      <Card title="القيود المحاسبية لهذا المستند">
        {related.loading ? (
          <Loading />
        ) : related.error ? (
          <ErrorBox message={related.error} />
        ) : entries.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>
            لا يوجد قيد محاسبي لهذا المستند بعد — قد يكون مسودة لم تُرحَّل، أو ورقة ليست مستندًا
            محاسبيًا (عرض سعر أو أمر شراء مثلًا).
          </p>
        ) : (
          <div className="table-wrap">
            <table className="table table--dense">
              <thead>
                <tr>
                  <th>القيد</th>
                  <th>التاريخ</th>
                  <th>المصدر</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => (
                  <tr key={entry.id}>
                    <td>{entry.number || `#${entry.id}`}</td>
                    <td className="nowrap">{fmtDateDMY(entry.entry_date)}</td>
                    <td>{entry.source_label || "—"}</td>
                    <td className="nowrap">
                      <span className="badge">{labelOf(DOCUMENT_STATUS_AR, entry.status)}</span>
                    </td>
                    <td className="row-actions">
                      <Link
                        className="btn btn-sm btn-primary"
                        to={`/accounting/journals?open=${entry.id}`}
                        title="فتح القيد في شاشة قيود اليومية"
                      >
                        عرض القيد
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

export default function SourceDocumentPage() {
  const { docType = "", id = "" } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const sheet = useLoad<PrintDocument>(
    () =>
      apiGet<PrintDocument>(
        `/printing/documents/${docType}/${id}/${companyId ? `?company=${companyId}` : ""}`,
      ),
    [docType, id, companyId],
  );
  const title = PRINT_DOC_TYPE_LABELS[docType as PrintDocType] ?? "مستند";

  return (
    <div>
      <PageHeader title={`${title} — المستند الأصلي`} subtitle="هذه هي ورقة المستند التي وُلّد منها القيد" />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/accounting/journals">
          ← رجوع للقيود
        </Link>
      </div>
      <SourceDocumentJournals docType={docType} id={id} companyId={companyId} />
      {sheet.loading ? (
        <Loading />
      ) : sheet.error ? (
        <ErrorBox message={sheet.error} />
      ) : sheet.data ? (
        <PrintPreview
          docType={docType as PrintDocType}
          document={sheet.data}
          title={sheet.data.title}
          showTemplates={false}
          onClose={() => navigate("/accounting/journals")}
        />
      ) : (
        <ErrorBox message="المستند غير موجود أو خارج نطاق فرعك." />
      )}
    </div>
  );
}
