// وضع عرض دفعة المورّد: بياناتها والفواتير التي سُدّدت وقيدها.
//
// المسودة تُرحَّل أو تُحذف؛ المرحّلة تُعكس بقيد — لا تعديل بعد الترحيل.
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type Allocation,
  type SupplierPayment,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Button } from "../components/Button";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { RowActions } from "../components/RowActions";
import { DocumentChatter } from "../components/DocumentChatter";
import { DocFields, DocSection, DocViewPage, JournalLink } from "../components/DocumentView";
import {
  DataTable,
  DocumentStatusBadge,
  ErrorBox,
  PaymentStatusBadge,
  useLoad,
} from "../components/ui";
import { fmtDateDMY } from "../dates";

export default function SupplierPaymentDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const canPost = hasPerm("purchasing:post");
  const canReverse = hasPerm("purchasing:reverse");
  const canDelete = hasPerm("purchasing:delete");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const record = useLoad<SupplierPayment>(
    () => apiGet<SupplierPayment>(`/purchasing/payments/${id}/?company=${companyId}`),
    [id, companyId, reloadKey],
  );

  const doc = record.data;
  const status = doc?.status ?? "POSTED";

  const run = async (work: () => Promise<unknown>, fallback: string) => {
    setBusy(true);
    setActionError(null);
    try {
      await work();
      setReloadKey((k) => k + 1);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : fallback);
    } finally {
      setBusy(false);
    }
  };

  const post = () => {
    if (
      !window.confirm(
        `ترحيل دفعة المورّد ${doc?.number ?? id} بمبلغ ${fmtMoney(doc?.amount ?? 0)}` +
          (doc?.supplier_name ? ` إلى ${doc.supplier_name}` : "") +
          "؟ سيُرحَّل قيد الصرف من الخزينة ويُخصم من مستحقات الفواتير.",
      )
    )
      return;
    void run(() => apiPostNoBody(`/purchasing/payments/${id}/post/`), "تعذّر ترحيل الدفعة");
  };

  const reverse = () => {
    if (
      !window.confirm(
        `عكس دفعة المورّد ${doc?.number ?? id} بمبلغ ${fmtMoney(doc?.amount ?? 0)}؟ ` +
          "سيُعكس القيد وحركة الخزينة وتعود المستحقات على الفواتير.",
      )
    )
      return;
    void run(() => apiPostNoBody(`/purchasing/payments/${id}/reverse/`), "تعذّر عكس الدفعة");
  };

  const removeDraft = () => {
    if (!window.confirm(`حذف مسودة دفعة المورّد ${doc?.number ?? id} نهائيًا؟ لا يمكن التراجع.`))
      return;
    setBusy(true);
    setActionError(null);
    apiDelete(`/purchasing/payments/${id}/?company=${companyId}`)
      .then(() => navigate("/purchasing/payments"))
      .catch((err) => setActionError(err instanceof Error ? err.message : "تعذّر حذف المسودة"))
      .finally(() => setBusy(false));
  };

  return (
    <DocViewPage
      title={doc ? `دفعة مورّد ${doc.number ?? `#${doc.id}`}` : "دفعة مورّد"}
      subtitle="عرض المستند — البيانات والفواتير المسددة والقيد"
      badge={doc ? <DocumentStatusBadge status={doc.status ?? "POSTED"} /> : undefined}
      backTo="/purchasing/payments"
      backLabel="← رجوع لمدفوعات الموردين"
      // هيد المستند: إجراء أساسي واحد ظاهر، والباقي في «…» (قاعدة الفواتير).
      actions={
        <RowActions
          primary={
            status === "DRAFT" && canPost ? (
              <Button variant="primary" size="sm" type="button" disabled={busy} onClick={post}>
                {busy ? "جارٍ التنفيذ…" : "ترحيل"}
              </Button>
            ) : null
          }
        >
          {status === "DRAFT" && canDelete && (
            <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={removeDraft}>
              حذف المسودة
            </Button>
          )}
          {status === "POSTED" && canReverse && (
            <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={reverse}>
              عكس بقيد
            </Button>
          )}
          <PrintDocumentButton docType="supplier_payment" id={Number(id)} />
        </RowActions>
      }
      loading={record.loading}
      error={record.error}
      missing={doc ? undefined : "الدفعة غير موجودة."}
    >
      {doc && (
        <>
          <ErrorBox message={actionError} />
          <p className="muted">
            {status === "DRAFT"
              ? "مسودة: لا حركة خزينة ولا قيد حتى تُرحَّل."
              : status === "POSTED"
                ? "الدفعة مرحّلة: لا تُعدَّل — الخطأ يُعكس بقيد."
                : "الدفعة معكوسة: قيدها وحركة خزينتها مردودان — للسجل فقط."}
          </p>

          <DocFields
            rows={[
              { label: "الرقم", value: doc.number ?? "—" },
              { label: "التاريخ", value: fmtDateDMY(doc.payment_date) },
              { label: "المورّد", value: doc.supplier_name ?? "—" },
              { label: "الفرع", value: doc.branch_name ?? "—" },
              { label: "حساب الخزينة / البنك", value: doc.treasury_name ?? "—" },
              { label: "المبلغ", value: fmtMoney(Number(doc.amount ?? 0)) },
              { label: "ملاحظات", value: doc.notes ?? "—", hideWhenEmpty: true },
              {
                label: "قيد الصرف",
                value: doc.journal_number ? (
                  <JournalLink number={doc.journal_number} />
                ) : (
                  "لم تُرحَّل بعد"
                ),
              },
            ]}
          />

          <DocSection title="الفواتير المسددة">
            {(doc.allocations ?? []).length === 0 ? (
              <p className="muted">
                لم تُخصَّص الدفعة على فواتير — المبلغ يبقى رصيدًا للمورّد.
              </p>
            ) : (
              <DataTable<Allocation>
                tableClassName="table--mobile-cards"
                rows={doc.allocations ?? []}
                rowKey={(row, index) => row.id ?? index}
                searchable={false}
                columns={[
                  {
                    key: "invoice",
                    header: "الفاتورة",
                    emphasis: "name",
                    render: (row) => (
                      <Link to={`/purchasing/invoices/${row.invoice}`}>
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
            <DocumentChatter endpoint={`/purchasing/payments/${doc.id}/history/`} />
          </DocSection>
        </>
      )}
    </DocViewPage>
  );
}
