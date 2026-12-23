// وضع عرض فاتورة البيع: المستند كامل كما يُقرأ — بيانات، وبنود، وإجماليات،
// وحالة، وبماذا سُدِّدت، وقيد الترحيل — مع أزرار تناسب حالته: تعديل للمسودة،
// وترحيل/اعتماد/إلغاء/عكس للمرحّلة، وطباعة في كل الحالات.
//
// المسودة تُعدَّل من شاشة التعديل (/retail/invoices/:id/edit)، والمرحّلة لا
// تُعدَّل: تُعكس بقيد بسبب مكتوب.
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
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
import { DocumentChatter } from "../components/DocumentChatter";
import { AttachmentsCard } from "../components/Attachments";
import {
  DocFields,
  DocSection,
  DocTotals,
  DocViewPage,
  JournalLink,
} from "../components/DocumentView";
import { DocumentStatusBadge, ErrorBox, PaymentStatusBadge, useLoad } from "../components/ui";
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
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const canEdit = hasPerm("retail:edit");
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const canApprove = hasPerm("retail:approve");
  const canDelete = hasPerm("retail:delete");
  const [busy, setBusy] = useState(false);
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
    void run(
      () => apiDelete(`/retail/invoices/${id}/?company=${companyId}`),
      "تعذّر حذف المسودة",
    );
  };

  const actions = (
    <>
      {EDITABLE.has(status) && canEdit && (
        <Link className="btn btn-primary btn-sm" to={`/retail/invoices/${id}/edit`}>
          تعديل
        </Link>
      )}
      {(status === "DRAFT" || status === "APPROVED") && canPost && (
        <Button variant="primary" size="sm" type="button" disabled={busy} onClick={post}>
          {busy ? "جارٍ التنفيذ…" : "ترحيل"}
        </Button>
      )}
      {status === "PENDING_APPROVAL" && canApprove && (
        <>
          <Button variant="primary" size="sm" type="button" disabled={busy} onClick={approve}>
            اعتماد
          </Button>
          <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={reject}>
            رفض
          </Button>
        </>
      )}
      {status === "APPROVED" && canApprove && (
        <>
          <Button variant="outline-secondary" size="sm" type="button" disabled={busy} onClick={returnToDraft}>
            إرجاع لمسودة
          </Button>
          <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={cancel}>
            إلغاء
          </Button>
        </>
      )}
      {status === "POSTED" && canReverse && (
        <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={reverse}>
          عكس بقيد
        </Button>
      )}
      {status === "DRAFT" && canDelete && (
        <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={removeDraft}>
          حذف المسودة
        </Button>
      )}
      <PrintDocumentButton docType="sales_invoice" id={Number(id)} />
    </>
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
            rows={[
              { label: "الرقم", value: doc.number ?? "— (يُمنح عند الترحيل)" },
              { label: "التاريخ", value: fmtDateDMY(doc.invoice_date) },
              { label: "الاستحقاق", value: doc.due_date ? fmtDateDMY(doc.due_date) : "—", hideWhenEmpty: true },
              { label: "العميل", value: doc.customer_name ?? "بيع نقدي" },
              { label: "الفرع", value: doc.branch_name ?? "—" },
              { label: "البائع", value: doc.salesman_name ?? "—", hideWhenEmpty: true },
              {
                label: "طريقة الدفع",
                value: labelOf(PAYMENT_METHOD_AR, doc.payment_method ?? "") || "—",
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
              {
                label: "قيد الترحيل",
                value: doc.journal_number ? <JournalLink number={doc.journal_number} /> : "لم تُرحَّل بعد",
              },
            ]}
          />

          <DocSection title="البنود">
            <div className="table-wrap">
              <table className="table">
                {/* أربعة أعمدة فقط: الوحدة والخصم والضريبة تنزل سطر تفاصيل
                    تحت اسم الصنف — لا تمرير أفقي في الشاشة (قرار ٢٣/١٢). */}
                <thead>
                  <tr>
                    <th>الصنف</th>
                    <th className="num">الكمية</th>
                    <th className="num">السعر</th>
                    <th className="num">إجمالي السطر</th>
                  </tr>
                </thead>
                <tbody>
                  {(doc.lines ?? []).map((line, index) => (
                    <tr key={line.id ?? index}>
                      <td>
                        {line.product_name ?? line.product}
                        <div className="muted small">
                          {[
                            line.unit_name ? `الوحدة: ${line.unit_name}` : null,
                            Number(line.discount_amount ?? 0)
                              ? `خصم: ${fmtMoney(Number(line.discount_amount))}`
                              : null,
                            `ضريبة ${line.tax_rate}%`,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </div>
                      </td>
                      <td className="num">{line.quantity}</td>
                      <td className="num">{fmtMoney(Number(line.unit_price ?? 0))}</td>
                      <td className="num">{fmtMoney(Number(line.line_total ?? 0))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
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
              <div className="table-wrap">
                <table className="table table--compact">
                  <thead>
                    <tr>
                      <th>المصدر</th>
                      <th>الرقم</th>
                      <th>تاريخ السداد</th>
                      <th className="num">المبلغ</th>
                      <th>المستند</th>
                    </tr>
                  </thead>
                  <tbody>
                    {settlements.map((row) => {
                      const href = settlementLink(row);
                      return (
                        <tr key={`${row.source}-${row.source_id}`}>
                          <td>{SOURCE_LABEL[row.source] ?? row.source}</td>
                          <td className="nowrap">{row.number || "—"}</td>
                          <td className="nowrap">{fmtDateDMY(row.date)}</td>
                          <td className="num">{fmtMoney(Number(row.amount))}</td>
                          <td>
                            {href ? (
                              <Link to={href}>
                                {row.source === "cheque"
                                  ? `شيك ${row.number}`
                                  : row.source === "receipt"
                                    ? `سند ${row.number}`
                                    : `دفعة ${row.number}`}
                              </Link>
                            ) : (
                              <span className="text-muted">—</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td colSpan={3}><strong>المتبقي</strong></td>
                      <td className="num"><strong>{fmtMoney(remaining)}</strong></td>
                      <td />
                    </tr>
                  </tfoot>
                </table>
              </div>
            )}
          </DocSection>

          <AttachmentsCard model="retail.salesinvoice" objectId={doc.id} title="مرفقات الفاتورة" />

          <DocSection title="السجل">
            <DocumentChatter endpoint={`/retail/invoices/${doc.id}/history/`} />
          </DocSection>
        </>
      )}
    </DocViewPage>
  );
}
