// وضع عرض فاتورة الشراء: بيانات وبنود وإجماليات وبماذا سُدِّدت وقيد الترحيل،
// مع أزرار تناسب الحالة: تعديل/ترحيل/حذف للمسودة، وعكس بقيد للمرحّلة.
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type InvoiceSettlement,
  type PurchaseInvoice,
  type PurchaseInvoiceLine,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Button } from "../components/Button";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { RowActions } from "../components/RowActions";
import { DocumentChatter } from "../components/DocumentChatter";
import { AttachmentsCard } from "../components/Attachments";
import {
  DocFields,
  DocSection,
  DocTotals,
  DocViewPage,
} from "../components/DocumentView";
import { InvoiceTabPanel, InvoiceTabs, type InvoiceTabKey } from "../components/InvoiceTabs";
import { JournalEntryCard } from "../components/JournalEntryCard";
import { PAYMENT_METHOD_AR, labelOf } from "../labels";
import { DataTable, DocumentStatusBadge, ErrorBox, PaymentStatusBadge, StatusBadge, useLoad } from "../components/ui";
import { fmtDateDMY } from "../dates";

/** المصدر كما يقرأه المحاسب: «شيك صادر رقم …» أو «دفعة مورّد رقم …». */
const SOURCE_LABEL: Record<InvoiceSettlement["source"], string> = {
  cheque: "شيك صادر",
  receipt: "سند قبض",
  payment: "دفعة مورّد",
  advance: "دفعة مقدمة",
};

function settlementLink(row: InvoiceSettlement): string | null {
  if (row.source === "cheque") return "/cheques";
  if (row.source === "payment") return "/purchasing/payments";
  return null;
}

export default function PurchaseInvoiceDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const canEdit = hasPerm("purchasing:edit");
  // النسخ يحتاج صلاحية الإنشاء نفسها اللي تحتاجها القائمة.
  const canCreate = hasPerm("purchasing:create");
  const canPost = hasPerm("purchasing:post");
  const canReverse = hasPerm("purchasing:reverse");
  const canDelete = hasPerm("purchasing:delete");
  const [busy, setBusy] = useState(false);
  // تاب المستند: البنود (مفتوح) · بيانات إضافية · القيود المحاسبية.
  const [tab, setTab] = useState<InvoiceTabKey>("lines");
  const [actionError, setActionError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const invoice = useLoad<PurchaseInvoice>(
    () => apiGet<PurchaseInvoice>(`/purchasing/invoices/${id}/?company=${companyId}`),
    [id, companyId, reloadKey],
  );

  const doc = invoice.data;
  const status = doc?.status ?? "";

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
    // الترحيل لا يُردّ إلا بقيد عكسي: ضغطة سهو تنشئ قيدًا وحركة مخزون.
    if (
      !window.confirm(
        `ترحيل فاتورة الشراء ${doc?.number ?? id} بمبلغ ${fmtMoney(doc?.total ?? 0)}؟ ` +
          "سيُنشأ قيد محاسبي وتُحدَّث تكلفة المخزون، ولا يمكن التراجع إلا بالعكس.",
      )
    )
      return;
    void run(() => apiPost(`/purchasing/invoices/${id}/post/`, {}), "تعذّر ترحيل الفاتورة");
  };

  const reverse = () => {
    const reason = window.prompt(
      `سبب عكس فاتورة الشراء ${doc?.number ?? id}؟ يُسجَّل في سجل التدقيق.`,
      "",
    );
    if (reason === null) return;
    if (!reason.trim()) {
      setActionError("عكس الفاتورة يحتاج سببًا مكتوبًا.");
      return;
    }
    void run(
      () => apiPost(`/purchasing/invoices/${id}/reverse/`, { reason: reason.trim() }),
      "تعذّر عكس الفاتورة",
    );
  };

  const removeDraft = () => {
    if (!window.confirm("حذف المسودة نهائيًا؟ لا يمكن التراجع.")) return;
    setBusy(true);
    setActionError(null);
    apiDelete(`/purchasing/invoices/${id}/`)
      .then(() => navigate("/purchasing/invoices"))
      .catch((err) =>
        setActionError(err instanceof Error ? err.message : "تعذّر حذف المسودة"),
      )
      .finally(() => setBusy(false));
  };

  // نسخ فاتورة الشراء: نفس مسار القائمة (/copy/) ثم فتح النسخة.
  const copyDoc = async () => {
    if (!canCreate) return;
    setBusy(true);
    setActionError(null);
    try {
      const clone = await apiPost<PurchaseInvoice>(`/purchasing/invoices/${id}/copy/`, {
        invoice_date: new Date().toISOString().slice(0, 10),
      });
      window.alert(`اتنسخت الفاتورة مسودة جديدة برقم ${clone.number ?? clone.id} وتاريخ اليوم.`);
      navigate(`/purchasing/invoices/${clone.id}`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر نسخ الفاتورة");
    } finally {
      setBusy(false);
    }
  };

  // هيد المستند: إجراء أساسي واحد ظاهر، والباقي في «…» (نفس قاعدة فاتورة البيع).
  const primaryAction =
    status === "DRAFT" && canPost ? (
      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={post}>
        {busy ? "جارٍ التنفيذ…" : "ترحيل"}
      </Button>
    ) : null;
  const actions = (
    <RowActions primary={primaryAction}>
      {canCreate && (
        <Button
          variant="outline-secondary"
          size="sm"
          type="button"
          disabled={busy}
          onClick={() => void copyDoc()}
          title="نسخ كل البنود والبيانات إلى مسودة جديدة برقم جديد وتاريخ اليوم"
        >
          نسخ
        </Button>
      )}
      {status === "DRAFT" && canEdit && (
        <Link className="btn btn-outline-secondary btn-sm" to={`/purchasing/invoices/${id}/edit`}>
          تعديل
        </Link>
      )}
      {status === "DRAFT" && canDelete && (
        <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={removeDraft}>
          حذف المسودة
        </Button>
      )}
      {status === "POSTED" && canReverse && (
        <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={reverse}>
          عكس بقيد
        </Button>
      )}
      <PrintDocumentButton docType="purchase_invoice" id={Number(id)} />
    </RowActions>
  );

  return (
    <DocViewPage
      title={doc ? `فاتورة شراء ${doc.number ?? `مسودة #${doc.id}`}` : "فاتورة شراء"}
      subtitle="عرض المستند — البيانات والبنود والإجماليات والسداد"
      badge={
        doc ? (
          <span className="doc-hero-actions">
            <DocumentStatusBadge status={doc.status} />
            {doc.status !== "REVERSED" && <PaymentStatusBadge status={doc.payment_status} />}
            {/* شيك صادر مربوط بالفاتورة ولم يُحصَّل: الحالة «مستحق» صح
                محاسبيًا (الشيك الصادر يسدد عند التحصيل فقط)، والوسم يقول
                إن عليها شيكًا وبكم — من نفس خريطة السداد في الخادم. */}
            {Number(doc.pending_cheque_amount ?? 0) > 0 && (
              <StatusBadge tone="amber">
                شيك صادر بانتظار التحصيل —{" "}
                {(doc.pending_cheques ?? [])
                  .map(
                    (cheque) =>
                      `شيك ${cheque.number}${cheque.due_date ? ` (استحقاق ${fmtDateDMY(cheque.due_date)})` : ""}`,
                  )
                  .join(" · ")}{" "}
                — {fmtMoney(Number(doc.pending_cheque_amount))}
              </StatusBadge>
            )}
          </span>
        ) : undefined
      }
      backTo="/purchasing/invoices"
      backLabel="← رجوع لفواتير الشراء"
      actions={actions}
      loading={invoice.loading}
      error={invoice.error}
      missing={doc ? undefined : "الفاتورة غير موجودة."}
    >
      {doc && (
        <>
          <ErrorBox message={actionError} />
          {status === "POSTED" && (
            <p className="muted">
              الفاتورة مرحّلة: لا تُعدَّل بعد الترحيل — تُعكس بقيد بسبب مكتوب.
            </p>
          )}

          <DocFields
            title="بيانات الفاتورة"
            rows={[
              { label: "الرقم", value: doc.number ?? "— (يُمنح عند الترحيل)" },
              { label: "التاريخ", value: fmtDateDMY(doc.invoice_date) },
              { label: "الاستحقاق", value: doc.due_date ? fmtDateDMY(doc.due_date) : "—", hideWhenEmpty: true },
              { label: "المورّد", value: doc.supplier_name ?? "—" },
              { label: "الفرع", value: doc.branch_name ?? "—" },
              {
                label: "طريقة الدفع",
                value: labelOf(PAYMENT_METHOD_AR, doc.payment_method ?? "") || "—",
              },
            ]}
          />

          <InvoiceTabs active={tab} onChange={setTab} idPrefix="purchase-invoice" />

          <InvoiceTabPanel tab="lines" active={tab === "lines"} idPrefix="purchase-invoice">
          <DocSection title="البنود">
            <DataTable<PurchaseInvoiceLine>
              tableClassName="table--mobile-cards"
              rows={doc.lines ?? []}
              rowKey={(line, index) => line.id ?? index}
              searchable={false}
              columns={[
                {
                  key: "product",
                  header: "الصنف",
                  emphasis: "name",
                  render: (line) => line.product_name ?? line.product,
                  // الوحدة والضريبة في سطر تفاصيل تحت الصنف: لا تمرير أفقي.
                  secondary: (line) =>
                    [
                      line.unit_name ? `الوحدة: ${line.unit_name}` : null,
                      `ضريبة ${line.tax_rate}%`,
                    ]
                      .filter(Boolean)
                      .join(" · "),
                },
                {
                  key: "quantity",
                  header: "الكمية",
                  numeric: true,
                  render: (line) => line.quantity,
                },
                {
                  key: "unit_cost",
                  header: "تكلفة الوحدة",
                  numeric: true,
                  render: (line) => fmtMoney(Number(line.unit_cost ?? 0)),
                },
                {
                  key: "line_total",
                  header: "إجمالي السطر",
                  numeric: true,
                  render: (line) => fmtMoney(Number(line.line_total ?? 0)),
                },
              ]}
            />
          </DocSection>

          <DocTotals
            rows={[
              { label: "الإجمالي قبل الضريبة", value: fmtMoney(Number(doc.subtotal ?? 0)) },
              { label: "الضريبة", value: fmtMoney(Number(doc.tax_total ?? 0)) },
              ...(Number(doc.wht_amount ?? 0) > 0
                ? [{ label: "خصم المنبع", value: fmtMoney(Number(doc.wht_amount ?? 0)) }]
                : []),
              { label: "الإجمالي", value: fmtMoney(Number(doc.total ?? 0)), strong: true },
              { label: "المسدَّد", value: fmtMoney(Number(doc.paid_amount ?? 0)) },
              { label: "المتبقي", value: fmtMoney(Number(doc.remaining_amount ?? 0)), strong: true },
            ]}
          />

          <DocSection title="بماذا سُدِّدت">
            {(doc.allocations ?? []).length === 0 ? (
              <p className="muted">لا يوجد سداد مسجَّل على هذه الفاتورة.</p>
            ) : (
              <DataTable
                tableClassName="table--mobile-cards table--compact"
                rowKey={(row) => `${row.source}-${row.source_id}`}
                emptyMessage="لا يوجد سداد مسجَّل على هذه الفاتورة."
                columns={[
                  {
                    key: "source",
                    header: "المصدر",
                    width: "7rem",
                    render: (row) => SOURCE_LABEL[row.source] ?? row.source,
                  },
                  { key: "number", header: "الرقم", width: "8.5rem", render: (row) => row.number || "—" },
                  {
                    key: "date",
                    header: "تاريخ السداد",
                    width: "7.5rem",
                    render: (row) => fmtDateDMY(row.date),
                  },
                  {
                    key: "amount",
                    header: "المبلغ",
                    align: "end",
                    width: "8rem",
                    emphasis: "total",
                    render: (row) => fmtMoney(Number(row.amount)),
                  },
                  {
                    key: "document",
                    header: "المستند",
                    text: true,
                    render: (row) => {
                      const href = settlementLink(row);
                      if (!href) return "—";
                      return (
                        <Link to={href}>
                          {row.source === "cheque" ? `شيك ${row.number}` : `دفعة ${row.number}`}
                        </Link>
                      );
                    },
                  },
                ]}
                rows={doc.allocations ?? []}
                footer={[
                  <strong key="label">المتبقي</strong>,
                  null,
                  null,
                  <strong key="value">{fmtMoney(Number(doc.remaining_amount ?? 0))}</strong>,
                  null,
                ]}
              />
            )}
          </DocSection>

          </InvoiceTabPanel>

          <InvoiceTabPanel tab="extra" active={tab === "extra"} idPrefix="purchase-invoice">
            <DocFields
              title="بيانات إضافية"
              rows={[
                { label: "مخزن الاستلام", value: doc.warehouse_name ?? "—", hideWhenEmpty: true },
                {
                  label: "العملة",
                  value:
                    doc.currency && Number(doc.exchange_rate ?? 1) !== 1
                      ? `أجنبية — سعر الصرف ${doc.exchange_rate}`
                      : "عملة الشركة",
                },
              ]}
            />
          </InvoiceTabPanel>

          <InvoiceTabPanel tab="journal" active={tab === "journal"} idPrefix="purchase-invoice">
            <JournalEntryCard
              sourceType="purchase_invoice"
              sourceId={doc.id}
              title="القيود المحاسبية"
            />
          </InvoiceTabPanel>

          <AttachmentsCard model="purchasing.purchaseinvoice" objectId={doc.id} title="مرفقات الفاتورة" />

          <DocSection title="السجل">
            <DocumentChatter endpoint={`/purchasing/invoices/${doc.id}/history/`} />
          </DocSection>
        </>
      )}
    </DocViewPage>
  );
}
