// صفحة تفاصيل فاتورة البيع: رأس + بنود + المدفوع/المتبقي + بماذا سُدِّدت.
// كانت القائمة بلا طريق لفتح الفاتورة، فربط الشيك/السند برقم الفاتورة
// لم يكن له هدف يُنقر عليه.
import { Link, useParams } from "react-router-dom";
import { apiGet, companyIdOf, fmtMoney, type InvoiceSettlement, type SalesInvoice } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, PaymentStatusBadge, useLoad } from "../components/ui";
import { fmtDateDMY } from "../dates";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";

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

export default function SalesInvoiceDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const companyId = companyIdOf(user);

  const invoice = useLoad<SalesInvoice>(
    () => apiGet<SalesInvoice>(`/retail/invoices/${id}/?company=${companyId}`),
    [id, companyId],
  );

  const doc = invoice.data;
  const settlements = doc?.allocations ?? [];
  const remaining = Number(doc?.remaining_amount ?? 0);

  return (
    <div>
      <PageHeader title={doc ? `فاتورة بيع ${doc.number ?? `#${doc.id}`}` : "فاتورة بيع"} />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/retail/invoices">
          ← رجوع لفواتير البيع
        </Link>
      </div>
      {invoice.loading ? (
        <Loading />
      ) : invoice.error ? (
        <ErrorBox message={invoice.error} />
      ) : !doc ? (
        <p className="muted">الفاتورة غير موجودة.</p>
      ) : (
        <>
          <Card title="بيانات الفاتورة">
            <div className="table-wrap">
              <table className="table table--compact">
                <tbody>
                  <tr><td>الحالة</td><td>{labelOf(DOCUMENT_STATUS_AR, doc.status ?? "")}</td></tr>
                  <tr><td>حالة السداد</td><td><PaymentStatusBadge status={doc.payment_status} /></td></tr>
                  <tr><td>العميل</td><td>{doc.customer_name ?? "—"}</td></tr>
                  <tr><td>الفرع</td><td>{doc.branch_name ?? "—"}</td></tr>
                  <tr><td>التاريخ</td><td className="nowrap">{fmtDateDMY(doc.invoice_date)}</td></tr>
                  {doc.due_date && <tr><td>الاستحقاق</td><td className="nowrap">{fmtDateDMY(doc.due_date)}</td></tr>}
                  <tr><td>الإجمالي</td><td className="num"><strong>{fmtMoney(doc.total ?? 0)}</strong></td></tr>
                  <tr><td>المسدَّد</td><td className="num">{fmtMoney(Number(doc.paid_amount ?? 0))}</td></tr>
                  <tr>
                    <td>المتبقي</td>
                    <td className="num"><strong>{fmtMoney(remaining)}</strong></td>
                  </tr>
                  {doc.journal_number && <tr><td>قيد الترحيل</td><td>{doc.journal_number}</td></tr>}
                </tbody>
              </table>
            </div>
          </Card>

          <Card title="بماذا سُدِّدت">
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
          </Card>

          <Card title="البنود">
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>الصنف</th><th>الكمية</th><th>سعر الوحدة</th><th>الضريبة %</th><th>الإجمالي</th></tr>
                </thead>
                <tbody>
                  {(doc.lines ?? []).map((line, index) => (
                    <tr key={line.id ?? index}>
                      <td>{line.product_name ?? line.product}</td>
                      <td>{line.quantity}</td>
                      <td className="num">{fmtMoney(Number(line.unit_price ?? 0))}</td>
                      <td>{line.tax_rate}</td>
                      <td className="num">{fmtMoney(Number(line.line_total ?? 0))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
