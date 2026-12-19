// صفحة تفاصيل فاتورة الشراء: كانت القائمة بلا أي طريق لفتح المستند،
// فالمسودة لا تُرحَّل ولا تُحذف — وتمنع إقفال السنة بلا مخرج من الشاشة.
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
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, PaymentStatusBadge } from "../components/ui";
import { fmtDateDMY } from "../dates";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";
import { Button } from "../components/Button";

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
  const canPost = hasPerm("purchasing:post");
  const canDelete = hasPerm("purchasing:delete");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const invoice = useLoad<PurchaseInvoice>(
    () => apiGet<PurchaseInvoice>(`/purchasing/invoices/${id}/?company=${companyId}`),
    [id, companyId, reloadKey],
  );

  const post = async () => {
    // الترحيل لا يُردّ إلا بقيد عكسي: ضغطة سهو تنشئ قيدًا وحركة مخزون.
    if (
      !window.confirm(
        "ترحيل فاتورة الشراء؟ سيُنشأ قيد محاسبي وتُحدَّث تكلفة المخزون، ولا يمكن التراجع إلا بالعكس.",
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await apiPost(`/purchasing/invoices/${id}/post/`, {});
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر ترحيل الفاتورة");
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!window.confirm("حذف المسودة نهائيًا؟ لا يمكن التراجع.")) return;
    setBusy(true);
    setError(null);
    try {
      await apiDelete(`/purchasing/invoices/${id}/`);
      navigate("/purchasing/invoices");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف المسودة");
      setBusy(false);
    }
  };

  const doc = invoice.data;

  return (
    <div>
      <PageHeader title={doc ? `فاتورة شراء ${doc.number ?? `مسودة #${doc.id}`}` : "فاتورة شراء"} />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/purchasing/invoices">
          ← رجوع لفواتير الشراء
        </Link>
      </div>
      {invoice.loading ? (
        <Loading />
      ) : invoice.error ? (
        <ErrorBox message={invoice.error} />
      ) : !doc ? (
        <p className="muted">الفاتورة غير موجودة.</p>
      ) : (
        <Card title="بيانات الفاتورة">
          <div className="table-wrap">
            <table className="table table--compact">
              <tbody>
                <tr><td>الحالة</td><td>{labelOf(DOCUMENT_STATUS_AR, doc.status ?? "")}</td></tr>
                <tr><td>حالة السداد</td><td><PaymentStatusBadge status={doc.payment_status} /></td></tr>
                <tr><td>المورّد</td><td>{doc.supplier_name ?? "—"}</td></tr>
                <tr><td>الفرع</td><td>{doc.branch_name ?? "—"}</td></tr>
                <tr><td>التاريخ</td><td className="nowrap">{fmtDateDMY(doc.invoice_date)}</td></tr>
                {doc.due_date && <tr><td>الاستحقاق</td><td className="nowrap">{fmtDateDMY(doc.due_date)}</td></tr>}
                <tr><td>الإجمالي قبل الضريبة</td><td className="num">{fmtMoney(doc.subtotal ?? 0)}</td></tr>
                <tr><td>الضريبة</td><td className="num">{fmtMoney(doc.tax_total ?? 0)}</td></tr>
                {Number(doc.wht_amount ?? 0) > 0 && (
                  <tr><td>خصم المنبع</td><td className="num">{fmtMoney(doc.wht_amount ?? 0)}</td></tr>
                )}
                <tr><td className="num"><strong>الإجمالي</strong></td><td><strong>{fmtMoney(doc.total ?? 0)}</strong></td></tr>
                {doc.journal_number && <tr><td>قيد الترحيل</td><td>{doc.journal_number}</td></tr>}
              </tbody>
            </table>
          </div>

          <h3 className="sub-title">البنود</h3>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>الصنف</th><th>الكمية</th><th>تكلفة الوحدة</th><th>الضريبة %</th><th>الإجمالي</th></tr>
              </thead>
              <tbody>
                {(doc.lines ?? []).map((line, index) => (
                  <tr key={line.id ?? index}>
                    <td>{line.product_name ?? line.product}</td>
                    <td>{line.quantity}</td>
                    <td className="num">{fmtMoney(line.unit_cost)}</td>
                    <td>{line.tax_rate}</td>
                    <td className="num">{fmtMoney(line.line_total ?? 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <h3 className="sub-title">بماذا سُدِّدت</h3>
          {(doc.allocations ?? []).length === 0 ? (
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
                  {(doc.allocations ?? []).map((row) => {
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
                              {row.source === "cheque" ? `شيك ${row.number}` : `دفعة ${row.number}`}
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
                    <td className="num"><strong>{fmtMoney(Number(doc.remaining_amount ?? 0))}</strong></td>
                    <td />
                  </tr>
                </tfoot>
              </table>
            </div>
          )}

          <ErrorBox message={error} />
          <div className="form-actions">
            {doc.status === "DRAFT" && canPost && (
              <Button variant="primary" type="button" disabled={busy} onClick={() => void post()}>
                {busy ? "جارٍ التنفيذ…" : "ترحيل الفاتورة"}
              </Button>
            )}
            {doc.status === "DRAFT" && canDelete && (
              <Button variant="outline-danger" type="button" disabled={busy} onClick={() => void remove()}>
                حذف المسودة
              </Button>
            )}
            {doc.status !== "DRAFT" && (
              <p className="muted">الفاتورة مرحّلة — تُعكس من زر «عكس» في قائمة فواتير الشراء، لا تُحذف.</p>
            )}
          </div>
        </Card>
      )}
    </div>
  );
}
