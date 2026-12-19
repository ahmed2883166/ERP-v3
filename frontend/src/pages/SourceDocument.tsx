// صفحة المستند الأصلي — يفتحها رقم المستند في شاشة قيود اليومية.
//
// الورقة تُبنى في الخادم (printing/documents.py) بنفس مسار معاينة الطباعة،
// فالمستند هنا هو نفسه الذي يُطبع: الترويسة والبنود والإجماليات والمبلغ
// بالحروف. لا نسخة ثانية من بيانات المستند في الواجهة.
import { Link, useNavigate, useParams } from "react-router-dom";
import { apiGet, companyIdOf } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import {
  PRINT_DOC_TYPE_LABELS,
  PrintPreview,
  type PrintDocType,
  type PrintDocument,
} from "../components/PrintPreview";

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
