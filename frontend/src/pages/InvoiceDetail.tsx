// وضع عرض فاتورة البيع: المستند كامل كما يُقرأ — بيانات، وبنود، وإجماليات،
// وحالة، وبماذا سُدِّدت، وقيد الترحيل — مع أزرار تناسب حالته: تعديل للمسودة،
// وترحيل/اعتماد/إلغاء/عكس للمرحّلة، وطباعة في كل الحالات.
//
// المسودة تُعدَّل من شاشة التعديل (/retail/invoices/:id/edit)، والمرحّلة لا
// تُعدَّل: تُعكس بقيد بسبب مكتوب.
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
  type InvoiceSettlement,
  type SalesInvoice,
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
import {
  DataTable,
  DocumentStatusBadge,
  ErrorBox,
  PaymentStatusBadge,
  StatusBadge,
  useLoad,
} from "../components/ui";
import { fmtDateDMY } from "../dates";
import { PAYMENT_METHOD_AR, labelOf } from "../labels";

/** المصدر كما يقرأه المحاسب: «شيك رقم …» أو «سند قبض رقم …». */
const SOURCE_LABEL: Record<InvoiceSettlement["source"], string> = {
  cheque: "شيك",
  receipt: "سند قبض",
  payment: "دفعة على الفاتورة",
  advance: "دفعة مقدمة",
};

/** رابط المستند الذي سدّد: الشيك صفحته، والسند صفحته، والمقدمة صفحتها. */
function settlementLink(row: InvoiceSettlement): string | null {
  if (row.source === "cheque") return "/cheques";
  if (row.source === "receipt") return "/retail/receipts";
  if (row.source === "advance") return "/retail/customer-advances";
  return null;
}

/** حالات تُعدَّل فيها الفاتورة (نفس قاعدة الخادم: المسودة والمرفوضة). */
const EDITABLE = new Set(["DRAFT", "REJECTED"]);

export default function SalesInvoiceDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canEdit = hasPerm("retail:edit");
  // النسخ يحتاج صلاحية الإنشاء نفسها اللي تحتاجها القائمة.
  const canCreate = hasPerm("retail:create");
  // تسجيل سداد من الفاتورة يفتح إيصال العميل، وصلاحيته صلاحية الإيصال نفسها.
  const canReceipt = hasPerm("retail:create") || hasPerm("partners:create");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const canApprove = hasPerm("retail:approve");
  const canDelete = hasPerm("retail:delete");
  const [busy, setBusy] = useState(false);
  // تاب المستند: البنود (مفتوح) · بيانات إضافية · القيود المحاسبية.
  const [tab, setTab] = useState<InvoiceTabKey>("lines");
  const [actionError, setActionError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const invoice = useLoad<SalesInvoice>(
    () => apiGet<SalesInvoice>(`/retail/invoices/${id}/?company=${companyId}`),
    [id, companyId, reloadKey],
  );

  const doc = invoice.data;
  const status = doc?.status ?? "";
  const settlements = doc?.allocations ?? [];
  const remaining = Number(doc?.remaining_amount ?? 0);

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
        `ترحيل الفاتورة ${doc?.number ?? id} بمبلغ ${fmtMoney(doc?.total ?? 0)}؟ ` +
          "سيُنشأ القيد وتُصرف البضاعة من المخزون.",
      )
    )
      return;
    void run(
      () => apiPost(`/retail/invoices/${id}/post/`, { warehouse: null }),
      "تعذّر ترحيل الفاتورة",
    );
  };

  const approve = () =>
    void run(() => apiPostNoBody(`/retail/invoices/${id}/approve/`), "تعذّر اعتماد الفاتورة");

  const reject = () => {
    const reason = window.prompt("سبب رفض الفاتورة؟ يُسجَّل في سجل التدقيق.", "");
    if (reason === null) return;
    if (!reason.trim()) {
      setActionError("اكتب سبب الرفض أولًا.");
      return;
    }
    void run(
      () => apiPost(`/retail/invoices/${id}/reject/`, { reason: reason.trim() }),
      "تعذّر رفض الفاتورة",
    );
  };

  const returnToDraft = () => {
    const reason = window.prompt(
      `سبب إرجاع الفاتورة ${doc?.number ?? id} إلى مسودة؟ سيُلغى اعتمادها وتعود قابلة للتعديل.`,
      "",
    );
    if (reason === null) return;
    if (!reason.trim()) {
      setActionError("اكتب سبب الإرجاع أولًا.");
      return;
    }
    void run(
      () => apiPost(`/retail/invoices/${id}/return-to-draft/`, { reason: reason.trim() }),
      "تعذّر إرجاع الفاتورة",
    );
  };

  const cancel = () => {
    if (
      !window.confirm(
        `إلغاء الفاتورة ${doc?.number ?? id} قبل الترحيل؟ تخرج من المعلّق بلا قيد ولا مخزون.`,
      )
    )
      return;
    void run(() => apiPostNoBody(`/retail/invoices/${id}/cancel/`), "تعذّر إلغاء الفاتورة");
  };

  const reverse = () => {
    const reason = window.prompt(
      `سبب عكس الفاتورة ${doc?.number ?? id}؟ يُسجَّل في سجل التدقيق.`,
      "",
    );
    if (reason === null) return;
    if (!reason.trim()) {
      setActionError("عكس الفاتورة يحتاج سببًا مكتوبًا.");
      return;
    }
    if (
      !window.confirm(
        `عكس الفاتورة ${doc?.number ?? id} بمبلغ ${fmtMoney(doc?.total ?? 0)}؟ ` +
          "سيُعكس القيد ويُعاد المخزون، ولا يمكن التراجع.",
      )
    )
      return;
    void run(
      () => apiPost(`/retail/invoices/${id}/reverse/`, { reason: reason.trim() }),
      "تعذّر عكس الفاتورة",
    );
  };

  const removeDraft = () => {
    if (!window.confirm(`حذف مسودة الفاتورة ${doc?.number ?? id} نهائيًا؟ لا يمكن التراجع.`)) return;
    // بعد الحذف نرجع للقائمة فورًا: البقاء على مسار المستند كان يعيد قراءته
    // المحذوفة فيظهر «No SalesInvoice matches the given query» وبانر تحميل.
    setBusy(true);
    setActionError(null);
    apiDelete(`/retail/invoices/${id}/?company=${companyId}`)
      .then(() => navigate("/retail/invoices"))
      .catch((err) => setActionError(err instanceof Error ? err.message : "تعذّر حذف المسودة"))
      .finally(() => setBusy(false));
  };

  // نسخ الفاتورة: نفس مسار القائمة (/copy/) — مسودة جديدة بكل البنود
  // والبيانات وبرقم جديد وتاريخ اليوم. من شاشة المستند نفتح النسخة مباشرة.
  const copyDoc = async () => {
    if (!canCreate) return;
    setBusy(true);
    setActionError(null);
    try {
      const clone = await apiPost<SalesInvoice>(`/retail/invoices/${id}/copy/`, {
        invoice_date: new Date().toISOString().slice(0, 10),
      });
      window.alert(`اتنسخت الفاتورة مسودة جديدة برقم ${clone.number ?? clone.id} وتاريخ اليوم.`);
      navigate(`/retail/invoices/${clone.id}`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر نسخ الفاتورة");
    } finally {
      setBusy(false);
    }
  };

  // هيد المستند: إجراء أساسي واحد ظاهر، والباقي في «…» (قاعدة أحمد:
  // «زر واحد ظاهر والباقي في ⋯» — شكوى بعثرة الإجراءات).
  const payAction =
    status === "POSTED" && remaining > 0.005 && canReceipt ? (
      <Link
        className="btn btn-primary btn-sm"
        to={`/retail/receipts/new?customer=${doc?.customer ?? ""}&invoice=${doc?.id ?? id}&amount=${remaining}`}
        title="تسجيل شيك أو دفعة على هذه الفاتورة — يُفتح إيصال العميل معبّى بالمتبقي"
      >
        تسجيل شيك/دفعة
      </Link>
    ) : null;
  const postAction =
    (status === "DRAFT" || status === "APPROVED") && canPost ? (
      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={post}>
        {busy ? "جارٍ التنفيذ…" : "ترحيل"}
      </Button>
    ) : null;
  const primaryAction = payAction ?? postAction;
  const actions = (
    <RowActions primary={primaryAction}>
      {EDITABLE.has(status) && canEdit && (
        <Link className="btn btn-outline-secondary btn-sm" to={`/retail/invoices/${id}/edit`}>
          تعديل
        </Link>
      )}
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
      {status === "PENDING_APPROVAL" && canApprove && (
        <>
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={approve}>
            اعتماد
          </Button>
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={reject}>
            رفض
          </Button>
        </>
      )}
      {status === "APPROVED" && canApprove && (
        <>
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={returnToDraft}>
            إرجاع لمسودة
          </Button>
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={cancel}>
            إلغاء
          </Button>
        </>
      )}
      {status === "POSTED" && canReverse && (
        <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={reverse}>
          عكس بقيد
        </Button>
      )}
      {/* بند ١٦: سداد الفاتورة من مكانها — يفتح سند القبض أو الشيك معبّأ
          مسبقًا بالعميل والفاتورة والمتبقي. الشاشة نفسها وقواعدها، والزر
          يظهر على فاتورة مرحّلة لها متبقٍّ فقط، وبصلاحية الترحيل. */}
      {status === "POSTED" && Number(doc?.remaining_amount ?? 0) > 0 && hasPerm("cheques:create") && (
        <Link
          className="btn btn-outline-secondary btn-sm"
          to={`/cheques/new?customer=${doc?.customer ?? ""}&invoice=${id}`}
        >
          تسجيل شيك
        </Link>
      )}
      {status === "DRAFT" && canDelete && (
        <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={removeDraft}>
          حذف المسودة
        </Button>
      )}
      <PrintDocumentButton docType="sales_invoice" id={Number(id)} />
    </RowActions>
  );

  /** لماذا لا يظهر «تعديل» — مكتوب لا صامت. */
  const lockedNote =
    status === "POSTED"
      ? "الفاتورة مرحّلة: لا تُعدَّل بعد الترحيل — تصحيحها بعكس بقيد ثم فاتورة جديدة."
      : status === "PENDING_APPROVAL"
        ? "الفاتورة بانتظار الاعتماد: مقفلة للتعديل حتى يقرر المعتمِد."
        : status === "APPROVED"
          ? "الفاتورة معتمدة: أرجِعها لمسودة أولًا إن أردت تعديلها."
          : status === "REVERSED" || status === "CANCELLED"
            ? "الفاتورة معكوسة أو ملغاة: للسجل فقط، لا تُعدَّل."
            : null;

  return (
    <DocViewPage
      title={doc ? `فاتورة بيع ${doc.number ?? `#${doc.id}`}` : "فاتورة بيع"}
      subtitle="عرض المستند — البيانات والبنود والإجماليات والسداد"
      badge={
        doc ? (
          <span className="doc-hero-actions">
            <DocumentStatusBadge status={doc.status} />
            {doc.status !== "REVERSED" && <PaymentStatusBadge status={doc.payment_status} />}
            {/* شيك مستلَم لم يُصفَّ: الذمة انتقلت للشيك فالحالة «مدفوعة»، لكن
                النقد لم يدخل. الوسم يقول ذلك صراحةً برقم الشيك واستحقاقه،
                ويختفي بمجرد التحصيل أو الارتداد. */}
            {Number(doc.pending_cheque_amount ?? 0) > 0 && (
              <StatusBadge tone="amber">
                مدفوعة بشيك تحت التحصيل —{" "}
                {(doc.pending_cheques ?? [])
                  .map((cheque) => `شيك ${cheque.number}${cheque.due_date ? ` (استحقاق ${fmtDateDMY(cheque.due_date)})` : ""}`)
                  .join(" · ")}
              </StatusBadge>
            )}
          </span>
        ) : undefined
      }
      backTo="/retail/invoices"
      backLabel="← رجوع لفواتير البيع"
      actions={actions}
      loading={invoice.loading}
      error={invoice.error}
      missing={doc ? undefined : "الفاتورة غير موجودة."}
    >
      {doc && (
        <>
          <ErrorBox message={actionError} />
          {lockedNote && <p className="muted">{lockedNote}</p>}

          <DocFields
            title="بيانات الفاتورة"
            rows={[
              { label: "الرقم", value: doc.number ?? "— (يُمنح عند الترحيل)" },
              { label: "التاريخ", value: fmtDateDMY(doc.invoice_date) },
              { label: "الاستحقاق", value: doc.due_date ? fmtDateDMY(doc.due_date) : "—", hideWhenEmpty: true },
              { label: "العميل", value: doc.customer_name ?? "بيع نقدي" },
              { label: "الفرع", value: doc.branch_name ?? "—" },
              {
                label: "طريقة الدفع",
                value: labelOf(PAYMENT_METHOD_AR, doc.payment_method ?? "") || "—",
              },
            ]}
          />

          <InvoiceTabs active={tab} onChange={setTab} idPrefix="sales-invoice" />

          <InvoiceTabPanel tab="lines" active={tab === "lines"} idPrefix="sales-invoice">
          <DocSection title="البنود">
            <DataTable
                tableClassName="table--mobile-cards table--compact"
                rowKey={(line, index) => line.id ?? index}
                emptyMessage="لا بنود في هذه الفاتورة."
                columns={[
                  {
                    key: "product",
                    header: "الصنف",
                    text: true,
                    emphasis: "name",
                    render: (line) => line.product_name ?? line.product,
                    secondary: (line) =>
                      [
                        line.unit_name ? `الوحدة: ${line.unit_name}` : null,
                        Number(line.discount_amount ?? 0)
                          ? `خصم: ${fmtMoney(Number(line.discount_amount))}`
                          : null,
                        `ضريبة ${line.tax_rate}%`,
                      ]
                        .filter(Boolean)
                        .join(" · "),
                  },
                  {
                    key: "qty",
                    header: "الكمية",
                    align: "end",
                    width: "6rem",
                    render: (line) => line.quantity,
                  },
                  {
                    key: "price",
                    header: "السعر",
                    align: "end",
                    width: "7.5rem",
                    render: (line) => fmtMoney(Number(line.unit_price ?? 0)),
                  },
                  {
                    key: "total",
                    header: "إجمالي السطر",
                    align: "end",
                    width: "8.5rem",
                    emphasis: "total",
                    render: (line) => fmtMoney(Number(line.line_total ?? 0)),
                  },
                ]}
                rows={doc.lines ?? []}
              />
          </DocSection>

          <DocTotals
            rows={[
              { label: "الإجمالي قبل الضريبة", value: fmtMoney(Number(doc.subtotal ?? 0)) },
              { label: "الخصم", value: fmtMoney(Number(doc.discount_total ?? 0)) },
              { label: "الضريبة", value: fmtMoney(Number(doc.tax_total ?? 0)) },
              ...(Number(doc.wht_amount ?? 0) > 0
                ? [{ label: "خصم المنبع", value: fmtMoney(Number(doc.wht_amount ?? 0)) }]
                : []),
              { label: "الإجمالي", value: fmtMoney(Number(doc.total ?? 0)), strong: true },
              { label: "المسدَّد", value: fmtMoney(Number(doc.paid_amount ?? 0)) },
              { label: "المرتجع", value: fmtMoney(Number(doc.returned_amount ?? 0)) },
              { label: "المتبقي", value: fmtMoney(remaining), strong: true },
            ]}
          />

          <DocSection title="بماذا سُدِّدت">
            {settlements.length === 0 ? (
              <p className="muted">لا يوجد سداد مسجَّل على هذه الفاتورة.</p>
            ) : (
              <DataTable
                tableClassName="table--mobile-cards"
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
                          {row.source === "cheque"
                            ? `شيك ${row.number}`
                            : row.source === "receipt"
                              ? `سند ${row.number}`
                              : `دفعة ${row.number}`}
                        </Link>
                      );
                    },
                  },
                ]}
                rows={settlements}
                footer={[
                  <strong key="label">المتبقي</strong>,
                  null,
                  null,
                  <strong key="value">{fmtMoney(remaining)}</strong>,
                  null,
                ]}
              />
            )}
          </DocSection>

          </InvoiceTabPanel>

          <InvoiceTabPanel tab="extra" active={tab === "extra"} idPrefix="sales-invoice">
            <DocFields
              title="بيانات إضافية"
              rows={[
                { label: "البائع", value: doc.salesman_name ?? "—", hideWhenEmpty: true },
                {
                  label: "نسبة عمولة المندوب",
                  value: Number(doc.commission_rate ?? 0) ? `${Number(doc.commission_rate)}%` : "—",
                  hideWhenEmpty: true,
                },
                {
                  label: "عمولة المندوب المستحقة",
                  value: Number(doc.commission_amount ?? 0) ? fmtMoney(doc.commission_amount) : "—",
                  hideWhenEmpty: true,
                },
                {
                  label: "العملة",
                  value:
                    doc.currency && Number(doc.exchange_rate ?? 1) !== 1
                      ? `أجنبية — سعر الصرف ${doc.exchange_rate}`
                      : "عملة الشركة",
                  hideWhenEmpty: true,
                },
                { label: "مرجع أمر الشراء", value: doc.po_reference ?? "—", hideWhenEmpty: true },
                { label: "ملاحظات", value: doc.notes ?? "—", hideWhenEmpty: true },
                { label: "شروط", value: doc.terms ?? "—", hideWhenEmpty: true },
              ]}
            />
          </InvoiceTabPanel>

          <InvoiceTabPanel tab="journal" active={tab === "journal"} idPrefix="sales-invoice">
            <JournalEntryCard
              sourceType="sales_invoice"
              sourceId={doc.id}
              title="القيود المحاسبية"
            />
          </InvoiceTabPanel>

          <AttachmentsCard model="retail.salesinvoice" objectId={doc.id} title="مرفقات الفاتورة" />

          <DocSection title="السجل">
            <DocumentChatter endpoint={`/retail/invoices/${doc.id}/history/`} />
          </DocSection>
        </>
      )}
    </DocViewPage>
  );
}
