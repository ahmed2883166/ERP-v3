// Commercial reports (read-only, reports:view). Seven pages sharing one
// filter shell: date range (default current month) or as-of date.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type ApAging,
  type ArAging,
  type BalanceSheet,
  type IncomeStatement,
  type SalesByCustomerRow,
  type SalesByPeriodRow,
  type SalesByProductRow,
  type StockReportRow, fmtQty} from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { PrintPreview } from "../components/PrintPreview";
import { monthStart, today } from "./commercial";
import type { ReactNode } from "react";

function ReportShell({
  title,
  subtitle,
  children,
  filters,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  filters: ReactNode;
}) {
  return (
    <div>
      <PageHeader title={title} subtitle={subtitle} />
      <Card title="الفترة">{filters}</Card>
      <Card title="النتيجة">{children}</Card>
    </div>
  );
}

function useReport<T>(path: string, deps: unknown[]) {
  // eslint-disable-next-line react-hooks/rules-of-hooks
  return useLoad<T>(() => apiGet<T>(path), deps);
}

function PeriodFilters({
  dateFrom,
  dateTo,
  setDateFrom,
  setDateTo,
  onApply,
}: {
  dateFrom: string;
  dateTo: string;
  setDateFrom: (v: string) => void;
  setDateTo: (v: string) => void;
  onApply: () => void;
}) {
  return (
    <div className="form-grid">
      <label className="field">
        <span>من</span>
        <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
      </label>
      <label className="field">
        <span>إلى</span>
        <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
      </label>
      <div className="form-actions">
        <button className="btn btn-primary" type="button" onClick={onApply}>
          عرض
        </button>
      </div>
    </div>
  );
}

function usePeriod() {
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  return { dateFrom, dateTo, setDateFrom, setDateTo, applied, apply: () => setApplied({ from: dateFrom, to: dateTo }) };
}

function MoneyRow({ label, value, bold }: { label: string; value: number; bold?: boolean }) {
  return (
    <tr>
      <td>{label}</td>
      <td>{bold ? <strong>{fmtMoney(value)}</strong> : fmtMoney(value)}</td>
    </tr>
  );
}

export function IncomeStatementPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<IncomeStatement>(
    `/reports/income-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  return (
    <ReportShell
      title="قائمة الدخل"
      subtitle="إيرادات − تكلفة البضاعة − مصروفات = صافي الربح"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <p className="muted">لا توجد بيانات.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <tbody>
              <MoneyRow label="الإيرادات" value={rep.data.revenue} />
              <MoneyRow label="تكلفة البضاعة المباعة" value={rep.data.cogs} />
              <MoneyRow label="مجمل الربح" value={rep.data.gross_profit} bold />
              <MoneyRow label="فروق التكلفة المعيارية" value={rep.data.standard_cost_variance} />
              <MoneyRow label="فروق المخزون" value={rep.data.stock_difference} />
              <MoneyRow label="مصروفات أخرى" value={rep.data.other_expenses} />
              <MoneyRow label="صافي الربح" value={rep.data.net_income} bold />
            </tbody>
          </table>
        </div>
      )}
    </ReportShell>
  );
}

export function BalanceSheetPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const rep = useReport<BalanceSheet>(
    `/reports/balance-sheet/?company=${companyId}&as_of=${applied}`,
    [companyId, applied],
  );
  return (
    <ReportShell
      title="الميزانية العمومية"
      subtitle="الأصول = الخصوم + حقوق الملكية"
      filters={
        <div className="form-grid">
          <label className="field">
            <span>في تاريخ</span>
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <p className="muted">لا توجد بيانات.</p>
      ) : (
        <>
          {!rep.data.balanced && (
            <ErrorBox message={`الميزانية غير متوازنة — الفرق ${fmtMoney(rep.data.difference)}`} />
          )}
          {rep.data.balanced && <div className="success-box">الميزانية متوازنة.</div>}
          <div className="table-wrap">
            <table className="table">
              <tbody>
                <MoneyRow label="الأصول" value={rep.data.assets} />
                <MoneyRow label="الخصوم" value={rep.data.liabilities} />
                <MoneyRow label="حقوق الملكية" value={rep.data.equity} />
                <MoneyRow label="صافي ربح الفترات" value={rep.data.net_income} />
                <MoneyRow label="إجمالي حقوق الملكية" value={rep.data.total_equity} bold />
                <MoneyRow label="الفرق" value={rep.data.difference} />
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

interface EquityMovements {
  period_profit: number;
  profit_closing: number;
  capital_movements: number;
  revaluation_movements: number;
  other_movements: number;
}

interface EquityComponent {
  key: string;
  label: string;
  codes: string[];
  opening: number;
  movements: EquityMovements;
  movement_total: number;
  closing: number;
}

interface EquityStatement {
  components: EquityComponent[];
  totals: {
    opening: number;
    movements: EquityMovements;
    movement_total: number;
    closing: number;
  };
  total_equity: number;
  balance_sheet_total_equity: number;
  check_difference: number;
}

export function EquityStatementPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<EquityStatement>(
    `/reports/equity-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  const movementCells = (m: EquityMovements) => (
    <>
      <td className="num">{fmtMoney(m.period_profit)}</td>
      <td className="num">{fmtMoney(m.profit_closing)}</td>
      <td className="num">{fmtMoney(m.capital_movements)}</td>
      <td className="num">{fmtMoney(m.revaluation_movements)}</td>
      <td className="num">{fmtMoney(m.other_movements)}</td>
    </>
  );
  return (
    <ReportShell
      title="قائمة التغيرات في حقوق الملكية"
      subtitle="رصيد أول الفترة + حركات الفترة = رصيد آخر الفترة لكل مكوّن"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <p className="muted">لا توجد بيانات.</p>
      ) : (
        <>
          {Number(rep.data.check_difference) !== 0 ? (
            <ErrorBox
              message={`إجمالي حقوق الملكية لا يطابق الميزانية — الفرق ${fmtMoney(rep.data.check_difference)}`}
            />
          ) : (
            <div className="success-box">
              إجمالي آخر الفترة يطابق إجمالي حقوق الملكية في الميزانية ({fmtMoney(rep.data.balance_sheet_total_equity)}).
            </div>
          )}
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المكوّن</th>
                  <th>رصيد أول الفترة</th>
                  <th>صافي ربح الفترة</th>
                  <th>إقفال الربح في الأرباح المرحلة</th>
                  <th>حركات رأس المال</th>
                  <th>حركات إعادة التقييم</th>
                  <th>حركات أخرى</th>
                  <th>إجمالي الحركة</th>
                  <th>رصيد آخر الفترة</th>
                </tr>
              </thead>
              <tbody>
                {rep.data.components.map((c) => (
                  <tr key={c.key}>
                    <td>
                      {c.label}
                      {c.codes.length > 0 ? ` (${c.codes.join("، ")})` : ""}
                    </td>
                    <td className="num">{fmtMoney(c.opening)}</td>
                    {movementCells(c.movements)}
                    <td className="num">{fmtMoney(c.movement_total)}</td>
                    <td><strong>{fmtMoney(c.closing)}</strong></td>
                  </tr>
                ))}
                <tr>
                  <td><strong>الإجمالي</strong></td>
                  <td><strong>{fmtMoney(rep.data.totals.opening)}</strong></td>
                  {movementCells(rep.data.totals.movements)}
                  <td><strong>{fmtMoney(rep.data.totals.movement_total)}</strong></td>
                  <td><strong>{fmtMoney(rep.data.totals.closing)}</strong></td>
                </tr>
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

export function ArAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const rep = useReport<ArAging>(
    `/reports/ar-aging/?company=${companyId}&as_of=${applied}`,
    [companyId, applied],
  );
  const companyName = typeof user?.company === "object" ? user.company?.name : "";
  return (
    <>
    <ReportShell
      title="أعمار الذمم المدينة"
      subtitle="مستحقات العملاء حسب عمر الفاتورة"
      filters={
        <div className="form-grid">
          <label className="field">
            <span>في تاريخ</span>
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </button>
            <button
              className="btn btn-outline-secondary"
              type="button"
              disabled={!rep.data}
              onClick={() => setShowPrint(true)}
            >
              طباعة / PDF
            </button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <p className="muted">لا توجد بيانات.</p>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الشريحة</th><th>المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={rep.data.buckets.current} />
                <MoneyRow label="1 – 30 يومًا" value={rep.data.buckets["1_30"]} />
                <MoneyRow label="31 – 60 يومًا" value={rep.data.buckets["31_60"]} />
                <MoneyRow label="61 – 90 يومًا" value={rep.data.buckets["61_90"]} />
                <MoneyRow label="أكثر من 90 يومًا" value={rep.data.buckets.over_90} />
                <MoneyRow label="الإجمالي" value={rep.data.total} bold />
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">حسب العميل</h3>
          {(rep.data.customers ?? []).length === 0 ? (
            <p className="muted">لا توجد مستحقات.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>العميل</th><th>غير مستحقة</th><th>1 – 30</th><th>31 – 60</th><th>61 – 90</th><th>+90</th><th>متأخر</th><th>الإجمالي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.customers.map((c, i) => (
                    <tr key={`${c.customer_name}-${i}`}>
                      <td>{c.customer_name}</td>
                      <td className="num">{fmtMoney(c.current)}</td>
                      <td className="num">{fmtMoney(c["1_30"])}</td>
                      <td className="num">{fmtMoney(c["31_60"])}</td>
                      <td className="num">{fmtMoney(c["61_90"])}</td>
                      <td className="num">{fmtMoney(c.over_90)}</td>
                      <td className="num">{fmtMoney(c.overdue ?? 0)}</td>
                      <td><strong>{fmtMoney(c.total)}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {rep.data.overdue != null && (
            <p className="muted">
              المتأخر عن تاريخ الاستحقاق: <strong>{fmtMoney(rep.data.overdue)}</strong>
            </p>
          )}
        </>
      )}
    </ReportShell>
    {showPrint && rep.data && (
      <PrintPreview
        docType="ar_aging"
        title={`أعمار الذمم المدينة — في ${applied}`}
        companyName={companyName}
        totals={[
          { label: "غير مستحقة بعد", value: fmtMoney(rep.data.buckets.current) },
          { label: "1 – 30 يومًا", value: fmtMoney(rep.data.buckets["1_30"]) },
          { label: "31 – 60 يومًا", value: fmtMoney(rep.data.buckets["31_60"]) },
          { label: "61 – 90 يومًا", value: fmtMoney(rep.data.buckets["61_90"]) },
          { label: "أكثر من 90 يومًا", value: fmtMoney(rep.data.buckets.over_90) },
          { label: "الإجمالي", value: fmtMoney(rep.data.total), strong: true },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <table>
          <thead>
            <tr>
              <th>العميل</th><th>غير مستحقة</th><th>1 – 30</th><th>31 – 60</th><th>61 – 90</th><th>+90</th><th>متأخر</th><th>الإجمالي</th>
            </tr>
          </thead>
          <tbody>
            {rep.data.customers.map((c, i) => (
              <tr key={`${c.customer_name}-${i}`}>
                <td>{c.customer_name}</td>
                <td className="num">{fmtMoney(c.current)}</td>
                      <td className="num">{fmtMoney(c["1_30"])}</td>
                <td className="num">{fmtMoney(c["31_60"])}</td>
                <td className="num">{fmtMoney(c["61_90"])}</td>
                <td className="num">{fmtMoney(c.over_90)}</td>
                <td className="num">{fmtMoney(c.overdue ?? 0)}</td>
                <td><strong>{fmtMoney(c.total)}</strong></td>
              </tr>
            ))}
          </tbody>
        </table>
      </PrintPreview>
    )}
    </>
  );
}

export function ApAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const rep = useReport<ApAging>(
    `/reports/ap-aging/?company=${companyId}&as_of=${applied}`,
    [companyId, applied],
  );
  const companyName = typeof user?.company === "object" ? user.company?.name : "";
  return (
    <>
    <ReportShell
      title="أعمار الذمم الدائنة"
      subtitle="مستحقات الموردين حسب عمر الفاتورة — مرآة أعمار الذمم المدينة"
      filters={
        <div className="form-grid">
          <label className="field">
            <span>في تاريخ</span>
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </button>
            <button
              className="btn btn-outline-secondary"
              type="button"
              disabled={!rep.data}
              onClick={() => setShowPrint(true)}
            >
              طباعة / PDF
            </button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <p className="muted">لا توجد بيانات.</p>
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الشريحة</th><th>المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={rep.data.buckets.current} />
                <MoneyRow label="1 – 30 يومًا" value={rep.data.buckets["1_30"]} />
                <MoneyRow label="31 – 60 يومًا" value={rep.data.buckets["31_60"]} />
                <MoneyRow label="61 – 90 يومًا" value={rep.data.buckets["61_90"]} />
                <MoneyRow label="أكثر من 90 يومًا" value={rep.data.buckets.over_90} />
                <MoneyRow label="المتأخر عن الاستحقاق" value={rep.data.overdue} />
                <MoneyRow label="الإجمالي" value={rep.data.total} bold />
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">حسب المورد</h3>
          {(rep.data.suppliers ?? []).length === 0 ? (
            <p className="muted">لا توجد مستحقات.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>المورد</th><th>غير مستحقة</th><th>1 – 30</th><th>31 – 60</th><th>61 – 90</th><th>+90</th><th>متأخر</th><th>الإجمالي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.suppliers.map((s, i) => (
                    <tr key={`${s.supplier_name}-${i}`}>
                      <td>{s.supplier_name}</td>
                      <td className="num">{fmtMoney(s.current)}</td>
                      <td className="num">{fmtMoney(s["1_30"])}</td>
                      <td className="num">{fmtMoney(s["31_60"])}</td>
                      <td className="num">{fmtMoney(s["61_90"])}</td>
                      <td className="num">{fmtMoney(s.over_90)}</td>
                      <td className="num">{fmtMoney(s.overdue ?? 0)}</td>
                      <td><strong>{fmtMoney(s.total)}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </ReportShell>
    {showPrint && rep.data && (
      <PrintPreview
        docType="ap_aging"
        title={`أعمار الذمم الدائنة — في ${applied}`}
        companyName={companyName}
        totals={[
          { label: "غير مستحقة بعد", value: fmtMoney(rep.data.buckets.current) },
          { label: "1 – 30 يومًا", value: fmtMoney(rep.data.buckets["1_30"]) },
          { label: "31 – 60 يومًا", value: fmtMoney(rep.data.buckets["31_60"]) },
          { label: "61 – 90 يومًا", value: fmtMoney(rep.data.buckets["61_90"]) },
          { label: "أكثر من 90 يومًا", value: fmtMoney(rep.data.buckets.over_90) },
          { label: "المتأخر عن الاستحقاق", value: fmtMoney(rep.data.overdue) },
          { label: "الإجمالي", value: fmtMoney(rep.data.total), strong: true },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <table>
          <thead>
            <tr>
              <th>المورد</th><th>غير مستحقة</th><th>1 – 30</th><th>31 – 60</th><th>61 – 90</th><th>+90</th><th>متأخر</th><th>الإجمالي</th>
            </tr>
          </thead>
          <tbody>
            {rep.data.suppliers.map((s, i) => (
              <tr key={`${s.supplier_name}-${i}`}>
                <td>{s.supplier_name}</td>
                <td className="num">{fmtMoney(s.current)}</td>
                      <td className="num">{fmtMoney(s["1_30"])}</td>
                <td className="num">{fmtMoney(s["31_60"])}</td>
                <td className="num">{fmtMoney(s["61_90"])}</td>
                <td className="num">{fmtMoney(s.over_90)}</td>
                <td className="num">{fmtMoney(s.overdue ?? 0)}</td>
                <td><strong>{fmtMoney(s.total)}</strong></td>
              </tr>
            ))}
          </tbody>
        </table>
      </PrintPreview>
    )}
    </>
  );
}

export function SalesByProductPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<{ rows: SalesByProductRow[]; total_revenue: number }>(
    `/reports/sales-by-product/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  return (
    <ReportShell
      title="المبيعات حسب المنتج"
      subtitle="الإيراد وتكلفة البضاعة ومجمل الربح لكل منتج"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <p className="muted">لا توجد مبيعات في هذه الفترة.</p>
      ) : (
        <>
          <div className="total-bar">
            إجمالي الإيراد: <strong>{fmtMoney(rep.data?.total_revenue ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th><th>الكود</th><th>الكمية</th><th>الإيراد</th><th>التكلفة</th><th>مجمل الربح</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r, i) => (
                  <tr key={`${r.product_name}-${i}`}>
                    <td>{r.product_name}</td>
                    <td>{r.sku ?? "—"}</td>
                    <td className="num">{fmtQty(r.quantity)}</td>
                    <td className="num">{fmtMoney(r.revenue)}</td>
                    <td className="num">{fmtMoney(r.cogs)}</td>
                    <td className="num">{fmtMoney(r.gross_profit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

export function SalesByCustomerPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const rep = useReport<{ rows: SalesByCustomerRow[]; total_net_sales: number }>(
    `/reports/sales-by-customer/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  return (
    <ReportShell
      title="المبيعات حسب العميل"
      subtitle="مبيعات كل عميل مطروحًا منها المرتجعات"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <p className="muted">لا توجد مبيعات في هذه الفترة.</p>
      ) : (
        <>
          <div className="total-bar">
            إجمالي صافي المبيعات: <strong>{fmtMoney(rep.data?.total_net_sales ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>العميل</th><th>عدد الفواتير</th><th>المبيعات</th><th>المرتجعات</th><th>صافي المبيعات</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r, i) => (
                  <tr key={`${r.customer_name}-${i}`}>
                    <td>{r.customer_name}</td>
                    <td>{r.invoices_count}</td>
                    <td className="num">{fmtMoney(r.sales)}</td>
                    <td className="num">{fmtMoney(r.returns)}</td>
                    <td><strong>{fmtMoney(r.net_sales)}</strong></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

export function SalesByPeriodPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const [group, setGroup] = useState("month");
  const [appliedGroup, setAppliedGroup] = useState("month");
  const rep = useReport<{ rows: SalesByPeriodRow[]; total: number }>(
    `/reports/sales-by-period/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}&group=${appliedGroup}`,
    [companyId, p.applied.from, p.applied.to, appliedGroup],
  );
  return (
    <ReportShell
      title="المبيعات حسب الفترة"
      subtitle="إجمالي المبيعات مجمّعة بالشهر أو باليوم"
      filters={
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <input type="date" value={p.dateFrom} onChange={(e) => p.setDateFrom(e.target.value)} />
          </label>
          <label className="field">
            <span>إلى</span>
            <input type="date" value={p.dateTo} onChange={(e) => p.setDateTo(e.target.value)} />
          </label>
          <label className="field">
            <span>التجميع</span>
            <select value={group} onChange={(e) => setGroup(e.target.value)}>
              <option value="month">شهري</option>
              <option value="day">يومي</option>
            </select>
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="button" onClick={() => { p.apply(); setAppliedGroup(group); }}>
              عرض
            </button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <p className="muted">لا توجد مبيعات في هذه الفترة.</p>
      ) : (
        <>
          <div className="total-bar">
            الإجمالي: <strong>{fmtMoney(rep.data?.total ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الفترة</th><th>عدد الفواتير</th><th>الإجمالي</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r) => (
                  <tr key={r.period}>
                    <td>{r.period}</td>
                    <td>{r.count}</td>
                    <td className="num">{fmtMoney(r.total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}

export function StockReportPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [branch, setBranch] = useState("");
  const [appliedBranch, setAppliedBranch] = useState("");
  const branches = useLoad<{ id: number; name: string }[]>(
    () => apiGet<{ id: number; name: string }[]>(`/core/branches/?company=${companyId}`),
    [companyId],
  );
  const rep = useReport<{ rows: StockReportRow[]; total_value: number }>(
    `/reports/stock/?company=${companyId}${appliedBranch ? `&branch=${appliedBranch}` : ""}`,
    [companyId, appliedBranch],
  );
  return (
    <ReportShell
      title="تقرير المخزون"
      subtitle="قيمة المخزون حسب المنتج والفرع والمخزن"
      filters={
        <div className="form-grid">
          <label className="field">
            <span>الفرع</span>
            <select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">— كل الفروع —</option>
              {(branches.data ?? []).map((b) => (
                <option key={b.id} value={String(b.id)}>{b.name}</option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <button className="btn btn-primary" type="button" onClick={() => setAppliedBranch(branch)}>
              عرض
            </button>
          </div>
        </div>
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <p className="muted">لا توجد أرصدة مخزون.</p>
      ) : (
        <>
          <div className="total-bar">
            إجمالي قيمة المخزون: <strong>{fmtMoney(rep.data?.total_value ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المنتج</th><th>الكود</th><th>الفرع</th><th>المخزن</th><th>كمية المخزن</th><th>إجمالي الفرع</th><th>التكلفة</th><th>القيمة</th><th>حد إعادة الطلب</th><th>الحالة</th>
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r, i) => (
                  <tr key={`${r.product_id ?? r.product_name}-${r.branch_id ?? ""}-${r.warehouse_id ?? "none"}-${i}`}>
                    <td>{r.product_name}</td>
                    <td>{r.sku ?? "—"}</td>
                    <td>{r.branch_name ?? "—"}</td>
                    <td>{r.warehouse_name ? `${r.warehouse_name}${r.warehouse_code ? ` (${r.warehouse_code})` : ""}` : "—"}</td>
                    <td className="num">{fmtQty(r.quantity)}</td>
                    <td className="num">{fmtQty(r.branch_quantity ?? r.quantity)}</td>
                    <td className="num">{fmtMoney(r.unit_cost)}</td>
                    <td className="num">{fmtMoney(r.value)}</td>
                    <td>{r.reorder_level ?? "—"}</td>
                    <td>{r.low_stock ? <span className="badge badge-off">منخفض</span> : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </ReportShell>
  );
}
