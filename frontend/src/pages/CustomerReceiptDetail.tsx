// وضع عرض إيصال العميل: بياناته والفواتير التي سدّدها وقيده.
//
// الإيصال يُنشأ مرحّلًا (لا مسودة ولا تعديل في الخادم): الخطأ يُعكس بقيد،
// فلا يظهر زر «تعديل» أصلًا، وتقول الشاشة السبب بدل أن تتركه يتساءل.
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Allocation, type CustomerReceipt } from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Button } from "../components/Button";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { DocumentChatter } from "../components/DocumentChatter";
import { DocFields, DocSection, DocViewPage, JournalLink } from "../components/DocumentView";
import {
  DataTable,
  DocumentStatusBadge,
  ErrorBox,
  PaymentStatusBadge,
  StatusBadge,
  useLoad,
} from "../components/ui";
import { fmtDateDMY } from "../dates";

export default function CustomerReceiptDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canReverse = hasPerm("retail:reverse");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const record = useLoad<CustomerReceipt>(
    () => apiGet<CustomerReceipt>(`/retail/customer-receipts/${id}/?company=${companyId}`),
    [id, companyId, reloadKey],
  );

  const doc = record.data;
  const reversed = doc?.status === "REVERSED";

  const reverse = () => {
    if (
      !window.confirm(
        `عكس إيصال القبض ${doc?.number ?? id} بمبلغ ${fmtMoney(doc?.amount ?? 0)}؟ ` +
          "سيُلغى قيد التحصيل وتُردّ الحركة من الخزينة وتعود ذمة الفواتير كما كانت.",
      )
    )
      return;
    setBusy(true);
    setActionError(null);
    apiPost(`/retail/customer-receipts/${id}/reverse/`, {})
      .then(() => setReloadKey((k) => k + 1))
      .catch((err) => setActionError(err instanceof Error ? err.message : "تعذّر عكس الإيصال"))
      .finally(() => setBusy(false));
  };

  return (
    <DocViewPage
      title={doc ? `إيصال قبض ${doc.number ?? `#${doc.id}`}` : "إيصال قبض"}
      subtitle="عرض المستند — البيانات والفواتير المسددة والقيد"
      badge={
        doc ? (
          <span className="doc-hero-actions">
            {reversed ? (
              <StatusBadge tone="red">معكوس</StatusBadge>
            ) : (
              <DocumentStatusBadge status={doc.status ?? "POSTED"} />
            )}
          </span>
        ) : undefined
      }
      backTo="/retail/receipts"
      backLabel="← رجوع لإيصالات العملاء"
      actions={
        <>
          {!reversed && canReverse && (
            <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={reverse}>
              {busy ? "جارٍ العكس…" : "عكس بقيد"}
            </Button>
          )}
          <PrintDocumentButton docType="customer_receipt" id={Number(id)} />
        </>
      }
      loading={record.loading}
      error={record.error}
      missing={doc ? undefined : "الإيصال غير موجود."}
    >
      {doc && (
        <>
          <ErrorBox message={actionError} />
          <p className="muted">
            {reversed
              ? "الإيصال معكوس: قيده وحركة خزينته مردودان — للسجل فقط."
              : "الإيصال يُسجَّل مرحّلًا ولا يُعدَّل بعد الحفظ — الخطأ يُعكس بقيد."}
          </p>

          <DocFields
            rows={[
              { label: "الرقم", value: doc.number ?? "—" },
              { label: "التاريخ", value: fmtDateDMY(doc.receipt_date) },
              { label: "العميل", value: doc.customer_name ?? "—" },
              { label: "الفرع", value: doc.branch_name ?? "—" },
              { label: "حساب الخزينة / البنك", value: doc.treasury_account_name ?? "—" },
              { label: "المبلغ", value: fmtMoney(Number(doc.amount ?? 0)) },
              { label: "ملاحظات", value: doc.notes ?? "—", hideWhenEmpty: true },
              {
                label: "قيد التحصيل",
                value: doc.journal_number ? <JournalLink number={doc.journal_number} /> : "—",
              },
            ]}
          />

          <DocSection title="الفواتير المسددة">
            {(doc.allocations ?? []).length === 0 ? (
              <p className="muted">
                لم يُخصَّص الإيصال على فواتير — المبلغ يبقى رصيدًا دائنًا للعميل (دفعة مقدمة).
              </p>
            ) : (
              <DataTable<Allocation>
                rows={doc.allocations ?? []}
                searchable={false}
                rowKey={(row, index) => row.id ?? index}
                columns={[
                  {
                    key: "invoice",
                    header: "الفاتورة",
                    emphasis: "name",
                    render: (row) => (
                      <Link to={`/retail/invoices/${row.invoice}`}>
                        {row.invoice_number ?? `فاتورة #${row.invoice}`}
                      </Link>
                    ),
                  },
                  {
                    key: "amount",
                    header: "المبلغ المخصَّص",
                    numeric: true,
                    render: (row) => fmtMoney(Number(row.amount)),
                  },
                  {
                    key: "payment_status",
                    header: "حالة سداد الفاتورة",
                    render: (row) => <PaymentStatusBadge status={row.invoice_payment_status} />,
                  },
                ]}
              />
            )}
          </DocSection>

          <DocSection title="السجل">
            <DocumentChatter endpoint={`/retail/customer-receipts/${doc.id}/history/`} />
          </DocSection>
        </>
      )}
    </DocViewPage>
  );
}
