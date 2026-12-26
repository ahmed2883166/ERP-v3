import { fmtMoney } from "../api";

/**
 * شريط إجماليات الفاتورة تحت سطور البنود: خانات ملوّنة (قبل الضريبة · خصم ·
 * ضريبة · إجمالي) بألوان الثيم نفسها، والإجمالي أوضح خانة وأكبر خط.
 *
 * الأرقام تُمرَّر جاهزة من حساب الشاشة نفسه (previewSalesInvoiceTotals في فاتورة
 * البيع، وpurchaseTotalsPreview في فاتورة الشراء) — الشريط يعرض ولا يعيد أي
 * حساب، حتى لا يختلف قرش عن الفوتر القديم أو عن الخادم.
 */
export interface InvoiceTotalsBarProps {
  /** صافي البنود بعد الخصم وقبل الضريبة (إجمالي البنود − الخصم + الإضافات − الخصومات الأخرى). */
  beforeTax: number;
  /** إجمالي البنود قبل الخصم — يظهر في سطر التفصيل حين يختلف عن صافي ما قبل الضريبة. */
  subtotal?: number;
  discount: number;
  additions?: number;
  deductions?: number;
  taxTotal: number;
  taxes: { rate: number; amount: number }[];
  total: number | null;
  exchangeRateMissing?: boolean;
  ariaLabel?: string;
}

export function InvoiceTotalsBar({
  beforeTax,
  subtotal,
  discount,
  additions = 0,
  deductions = 0,
  taxTotal,
  taxes,
  total,
  exchangeRateMissing = false,
  ariaLabel = "ملخص إجماليات الفاتورة",
}: InvoiceTotalsBarProps) {
  return (
    <>
      <div className="invoice-totals-bar" role="group" aria-label={ariaLabel}>
        <div className="invoice-totals-cell invoice-totals-cell--before-tax">
          <span className="invoice-totals-cell-label">الإجمالي قبل الضريبة</span>
          <strong className="invoice-totals-cell-value">{fmtMoney(beforeTax)}</strong>
          {subtotal != null && subtotal !== beforeTax && (
            <small className="invoice-totals-cell-note">
              <span>البنود قبل الخصم</span>
              <strong>{fmtMoney(subtotal)}</strong>
            </small>
          )}
          {additions > 0 && (
            <small className="invoice-totals-cell-note">
              <span>إضافات</span>
              <strong>+ {fmtMoney(additions)}</strong>
            </small>
          )}
          {deductions > 0 && (
            <small className="invoice-totals-cell-note">
              <span>خصومات أخرى</span>
              <strong>− {fmtMoney(deductions)}</strong>
            </small>
          )}
        </div>
        <div
          className={`invoice-totals-cell invoice-totals-cell--discount${
            discount > 0 ? " is-active" : ""
          }`}
        >
          <span className="invoice-totals-cell-label">الخصم</span>
          <strong className="invoice-totals-cell-value">− {fmtMoney(discount)}</strong>
        </div>
        <div className="invoice-totals-cell invoice-totals-cell--tax">
          <span className="invoice-totals-cell-label">
            {taxes.length === 1 ? `الضريبة ${taxes[0].rate}%` : "الضريبة"}
          </span>
          <strong className="invoice-totals-cell-value">{fmtMoney(taxTotal)}</strong>
          {taxes.length === 0 && (
            <small className="invoice-totals-cell-note">
              <span>الضريبة 0%</span>
              <strong>{fmtMoney(0)}</strong>
            </small>
          )}
          {taxes.length > 1 &&
            taxes.map((tax) => (
              <small key={tax.rate} className="invoice-totals-cell-note">
                <span>الضريبة {tax.rate}%</span>
                <strong>{fmtMoney(tax.amount)}</strong>
              </small>
            ))}
          {taxes.length > 1 && (
            <small className="invoice-totals-cell-note invoice-totals-cell-note--sum">
              <span>إجمالي الضريبة</span>
              <strong>{fmtMoney(taxTotal)}</strong>
            </small>
          )}
        </div>
        <div className="invoice-totals-cell invoice-totals-cell--total">
          <span className="invoice-totals-cell-label">الإجمالي النهائي</span>
          <strong className="invoice-totals-cell-value">
            {total == null ? "—" : fmtMoney(total)}
          </strong>
        </div>
      </div>
      {exchangeRateMissing && (
        <p className="invoice-summary-warning">
          لا يوجد سعر صرف مسجل في تاريخ الفاتورة؛ لا يمكن تأكيد الضريبة والإجمالي النهائي.
        </p>
      )}
    </>
  );
}
