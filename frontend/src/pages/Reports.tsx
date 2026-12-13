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
  type StockReportRow,
} from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../components/ui";
import { PrintPreview } from "../components/PrintPreview";
import { monthStart, today } from "./commercial";
import type { ReactNode } from "react";
import { ReportExport } from "../components/ReportExport";
import { ReportEmpty } from "../components/ReportEmpty";
import { ReportPrint } from "../components/ReportPrint";
import { fmtPeriodArLong } from "../datesAr";
import { DateInput } from "../components/DateInput";

function ReportShell({
  title,
  subtitle,
  children,
  filters,
  exportUrl,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  filters: ReactNode;
  /** مسار التقرير مع فلاتر الشاشة المطبَّقة — لأزرار التصدير. */
  exportUrl: string;
}) {
  const [exportPath, exportQuery] = exportUrl.split("?");
  return (
    <div>
      <PageHeader title={title} subtitle={subtitle} />
      <Card title="الفترة">
        <div className="form-grid-inline">
          {filters}
          <ReportExport path={exportPath} query={exportQuery ?? ""} />
        </div>
      </Card>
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
    <div className="form-grid-inline">
      <label className="field">
        <span>من</span>
        <DateInput value={dateFrom} onChange={setDateFrom} />
      </label>
      <label className="field">
        <span>إلى</span>
        <DateInput value={dateTo} onChange={setDateTo} />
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
      <td className="num col-pin-end">{bold ? <strong>{fmtMoney(value)}</strong> : fmtMoney(value)}</td>
    </tr>
  );
}

export function IncomeStatementPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const p = usePeriod();
  const [showPrint, setShowPrint] = useState(false);
  const rep = useReport<IncomeStatement>(
    `/reports/income-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`,
    [companyId, p.applied.from, p.applied.to],
  );
  return (
    <>
    <ReportShell
      title="قائمة الدخل"
      exportUrl={`/reports/income-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
      subtitle="إيرادات − تكلفة البضاعة − مصروفات = صافي الربح"
      filters={
        <PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />
      }
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !rep.data ? (
        <p className="muted">لا توجد بيانات.</p>
      ) : (
        <div className="table-wrap">
          <table className="table table--compact">
            <tbody>
              <MoneyRow label="الإيرادات" value={rep.data.revenue} />
              <MoneyRow label="تكلفة البضاعة المباعة" value={rep.data.cogs} />
              <MoneyRow label="مجمل الربح" value={rep.data.gross_profit} bold />
              <MoneyRow label="فروق التكلفة المعيارية" value={rep.data.standard_cost_variance} />
              <MoneyRow label="فروق المخزون" value={rep.data.stock_difference} />
              {/* الخادم يخصم تكاليف المشاريع من صافي الربح؛ بلا هذا الصف
                  كانت صفوف الشاشة لا تجمع إلى الصافي المعروض. */}
              <MoneyRow label="تكاليف المشاريع" value={rep.data.project_costs} />
              <MoneyRow label="مصروفات أخرى" value={rep.data.other_expenses} />
              <MoneyRow label="صافي الربح" value={rep.data.net_income} bold />
            </tbody>
          </table>
        </div>
      )}
      <div className="form-actions" style={{ marginTop: "0.75rem" }}>
        <button
          type="button"
          className="btn btn-outline-secondary"
          disabled={!rep.data}
          onClick={() => setShowPrint(true)}
        >
          طباعة / PDF
        </button>
      </div>
    </ReportShell>
    {showPrint && rep.data && (
      <ReportPrint
        docType="income_statement"
        title="قائمة الدخل"
        period={fmtPeriodArLong(p.applied.from, p.applied.to)}
        sections={[
          {
            columns: ["البند", "القيمة"],
            numericFrom: 1,
            rows: [
              ["الإيرادات", fmtMoney(rep.data.revenue)],
              ["تكلفة البضاعة المباعة", fmtMoney(rep.data.cogs)],
              ["مجمل الربح", fmtMoney(rep.data.gross_profit)],
              ["فروق التكلفة المعيارية", fmtMoney(rep.data.standard_cost_variance)],
              ["فروق المخزون", fmtMoney(rep.data.stock_difference)],
              ["تكاليف المشاريع", fmtMoney(rep.data.project_costs)],
              ["مصروفات أخرى", fmtMoney(rep.data.other_expenses)],
            ],
            totalRow: ["صافي الربح", fmtMoney(rep.data.net_income)],
          },
        ]}
        onClose={() => setShowPrint(false)}
      />
    )}
    </>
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
      exportUrl={`/reports/balance-sheet/?company=${companyId}&as_of=${applied}`}
      subtitle="الأصول = الخصوم + حقوق الملكية"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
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
            <table className="table table--compact">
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
      <td>{fmtMoney(m.period_profit)}</td>
      <td>{fmtMoney(m.profit_closing)}</td>
      <td>{fmtMoney(m.capital_movements)}</td>
      <td>{fmtMoney(m.revaluation_movements)}</td>
      <td>{fmtMoney(m.other_movements)}</td>
    </>
  );
  return (
    <ReportShell
      title="قائمة التغيرات في حقوق الملكية"
      exportUrl={`/reports/equity-statement/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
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
                    <td>{fmtMoney(c.opening)}</td>
                    {movementCells(c.movements)}
                    <td>{fmtMoney(c.movement_total)}</td>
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
      exportUrl={`/reports/ar-aging/?company=${companyId}&as_of=${applied}`}
      subtitle="مستحقات العملاء حسب عمر الفاتورة"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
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
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>الشريحة</th><th className="col-pin-end">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={rep.data.buckets.current} />
                <MoneyRow label="من 1 إلى 30 يومًا" value={rep.data.buckets["1_30"]} />
                <MoneyRow label="من 31 إلى 60 يومًا" value={rep.data.buckets["31_60"]} />
                <MoneyRow label="من 61 إلى 90 يومًا" value={rep.data.buckets["61_90"]} />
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
              <table className="table table--sticky-first">
                <thead>
                  <tr>
                    <th>العميل</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th className="col-pin-end">الإجمالي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.customers.map((c, i) => (
                    <tr key={`${c.customer_name}-${i}`}>
                      <td>{c.customer_name}</td>
                      <td>{fmtMoney(c.current)}</td>
                      <td>{fmtMoney(c["1_30"])}</td>
                      <td>{fmtMoney(c["31_60"])}</td>
                      <td>{fmtMoney(c["61_90"])}</td>
                      <td>{fmtMoney(c.over_90)}</td>
                      <td>{fmtMoney(c.overdue ?? 0)}</td>
                      <td className="col-pin-end"><strong>{fmtMoney(c.total)}</strong></td>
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
          { label: "من 1 إلى 30 يومًا", value: fmtMoney(rep.data.buckets["1_30"]) },
          { label: "من 31 إلى 60 يومًا", value: fmtMoney(rep.data.buckets["31_60"]) },
          { label: "من 61 إلى 90 يومًا", value: fmtMoney(rep.data.buckets["61_90"]) },
          { label: "أكثر من 90 يومًا", value: fmtMoney(rep.data.buckets.over_90) },
          { label: "الإجمالي", value: fmtMoney(rep.data.total), strong: true },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <table>
          <thead>
            <tr>
              <th>العميل</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th>الإجمالي</th>
            </tr>
          </thead>
          <tbody>
            {rep.data.customers.map((c, i) => (
              <tr key={`${c.customer_name}-${i}`}>
                <td>{c.customer_name}</td>
                <td>{fmtMoney(c.current)}</td>
                      <td>{fmtMoney(c["1_30"])}</td>
                <td>{fmtMoney(c["31_60"])}</td>
                <td>{fmtMoney(c["61_90"])}</td>
                <td>{fmtMoney(c.over_90)}</td>
                <td>{fmtMoney(c.overdue ?? 0)}</td>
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


type MedicalAgingRow = {
  partner_id: number | string;
  partner_name: string;
  current: string;
  "1_30": string;
  "31_60": string;
  "61_90": string;
  over_90: string;
  total: string;
  overdue: string;
};

type MedicalReceivablesAging = {
  as_of: string;
  buckets: { current: string; "1_30": string; "31_60": string; "61_90": string; over_90: string };
  total: string;
  patient_total: string;
  insurance_total: string;
  overdue: string;
  patients: MedicalAgingRow[];
  insurers: MedicalAgingRow[];
};

function MedicalAgingTable({ rows, label }: { rows: MedicalAgingRow[]; label: string }) {
  if (!rows || rows.length === 0) return <p className="muted">لا توجد مستحقات.</p>;
  return (
    <div className="table-wrap">
      <table className="table table--sticky-first">
        <thead>
          <tr>
            <th>{label}</th><th>غير مستحقة</th><th>من 1 إلى 30 يومًا</th><th>من 31 إلى 60 يومًا</th><th>من 61 إلى 90 يومًا</th><th>أكثر من 90 يومًا</th><th>متأخر</th><th className="col-pin-end">الإجمالي</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={`${r.partner_name}-${i}`}>
              <td>{r.partner_name}</td>
              <td>{fmtMoney(r.current)}</td>
              <td>{fmtMoney(r["1_30"])}</td>
              <td>{fmtMoney(r["31_60"])}</td>
              <td>{fmtMoney(r["61_90"])}</td>
              <td>{fmtMoney(r.over_90)}</td>
              <td>{fmtMoney(r.overdue)}</td>
              <td className="col-pin-end"><strong>{fmtMoney(r.total)}</strong></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function MedicalReceivablesAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [applied, setApplied] = useState(today());
  const rep = useReport<MedicalReceivablesAging>(
    `/reports/medical-receivables-aging/?company=${companyId}&as_of=${applied}`,
    [companyId, applied],
  );
  return (
    <ReportShell
      title="أعمار ذمم المرضى والتأمين"
      subtitle="حصة المريض (1100) وحصة شركات التأمين (1120) حسب عمر الفاتورة"
      exportUrl={`/reports/medical-receivables-aging/?company=${companyId}&as_of=${applied}`}
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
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
          <div className="table-wrap">
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>الشريحة</th><th className="col-pin-end">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={Number(rep.data.buckets.current)} />
                <MoneyRow label="من 1 إلى 30 يومًا" value={Number(rep.data.buckets["1_30"])} />
                <MoneyRow label="من 31 إلى 60 يومًا" value={Number(rep.data.buckets["31_60"])} />
                <MoneyRow label="من 61 إلى 90 يومًا" value={Number(rep.data.buckets["61_90"])} />
                <MoneyRow label="أكثر من 90 يومًا" value={Number(rep.data.buckets.over_90)} />
                <MoneyRow label="الإجمالي" value={Number(rep.data.total)} bold />
                <MoneyRow label="منها: المرضى" value={Number(rep.data.patient_total)} />
                <MoneyRow label="منها: شركات التأمين" value={Number(rep.data.insurance_total)} />
              </tbody>
            </table>
          </div>
          <h3 className="sub-title">حسب المريض</h3>
          <MedicalAgingTable rows={rep.data.patients} label="المريض" />
          <h3 className="sub-title">حسب شركة التأمين</h3>
          <MedicalAgingTable rows={rep.data.insurers} label="شركة التأمين" />
          <p className="muted">
            المتأخر عن تاريخ الفاتورة: <strong>{fmtMoney(rep.data.overdue)}</strong>
          </p>
        </>
      )}
    </ReportShell>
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
      exportUrl={`/reports/ap-aging/?company=${companyId}&as_of=${applied}`}
      subtitle="مستحقات الموردين حسب عمر الفاتورة — مرآة أعمار الذمم المدينة"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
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
            <table className="table table--compact">
              <thead>
                <tr>
                  <th>الشريحة</th><th className="col-pin-end">المبلغ</th>
                </tr>
              </thead>
              <tbody>
                <MoneyRow label="غير مستحقة بعد" value={rep.data.buckets.current} />
                <MoneyRow label="من 1 إلى 30 يومًا" value={rep.data.buckets["1_30"]} />
                <MoneyRow label="من 31 إلى 60 يومًا" value={rep.data.buckets["31_60"]} />
                <MoneyRow label="من 61 إلى 90 يومًا" value={rep.data.buckets["61_90"]} />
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
              <table className="table table--sticky-first">
                <thead>
                  <tr>
                    <th>المورد</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th className="col-pin-end">الإجمالي</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.suppliers.map((s, i) => (
                    <tr key={`${s.supplier_name}-${i}`}>
                      <td>{s.supplier_name}</td>
                      <td>{fmtMoney(s.current)}</td>
                      <td>{fmtMoney(s["1_30"])}</td>
                      <td>{fmtMoney(s["31_60"])}</td>
                      <td>{fmtMoney(s["61_90"])}</td>
                      <td>{fmtMoney(s.over_90)}</td>
                      <td>{fmtMoney(s.overdue ?? 0)}</td>
                      <td className="col-pin-end"><strong>{fmtMoney(s.total)}</strong></td>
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
          { label: "من 1 إلى 30 يومًا", value: fmtMoney(rep.data.buckets["1_30"]) },
          { label: "من 31 إلى 60 يومًا", value: fmtMoney(rep.data.buckets["31_60"]) },
          { label: "من 61 إلى 90 يومًا", value: fmtMoney(rep.data.buckets["61_90"]) },
          { label: "أكثر من 90 يومًا", value: fmtMoney(rep.data.buckets.over_90) },
          { label: "المتأخر عن الاستحقاق", value: fmtMoney(rep.data.overdue) },
          { label: "الإجمالي", value: fmtMoney(rep.data.total), strong: true },
        ]}
        onClose={() => setShowPrint(false)}
      >
        <table>
          <thead>
            <tr>
              <th>المورد</th><th>غير مستحقة</th><th>من 1 إلى 30</th><th>من 31 إلى 60</th><th>من 61 إلى 90</th><th>أكثر من 90</th><th>متأخر</th><th>الإجمالي</th>
            </tr>
          </thead>
          <tbody>
            {rep.data.suppliers.map((s, i) => (
              <tr key={`${s.supplier_name}-${i}`}>
                <td>{s.supplier_name}</td>
                <td>{fmtMoney(s.current)}</td>
                      <td>{fmtMoney(s["1_30"])}</td>
                <td>{fmtMoney(s["31_60"])}</td>
                <td>{fmtMoney(s["61_90"])}</td>
                <td>{fmtMoney(s.over_90)}</td>
                <td>{fmtMoney(s.overdue ?? 0)}</td>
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
      exportUrl={`/reports/sales-by-product/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
      subtitle="الإيراد وتكلفة البضاعة ومجمل الربح لكل منتج"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <ReportEmpty from={p.applied.from} to={p.applied.to} />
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
                    <td>{r.quantity}</td>
                    <td>{fmtMoney(r.revenue)}</td>
                    <td>{fmtMoney(r.cogs)}</td>
                    <td>{fmtMoney(r.gross_profit)}</td>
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
      exportUrl={`/reports/sales-by-customer/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}`}
      subtitle="مبيعات كل عميل مطروحًا منها المرتجعات"
      filters={<PeriodFilters dateFrom={p.dateFrom} dateTo={p.dateTo} setDateFrom={p.setDateFrom} setDateTo={p.setDateTo} onApply={p.apply} />}
    >
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : (rep.data?.rows ?? []).length === 0 ? (
        <ReportEmpty from={p.applied.from} to={p.applied.to} />
      ) : (
        <>
          <div className="total-bar">
            إجمالي صافي المبيعات: <strong>{fmtMoney(rep.data?.total_net_sales ?? 0)}</strong>
          </div>
          <div className="table-wrap">
            <table className="table table--sticky-first">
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
                    <td>{fmtMoney(r.sales)}</td>
                    <td>{fmtMoney(r.returns)}</td>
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
      exportUrl={`/reports/sales-by-period/?company=${companyId}&date_from=${p.applied.from}&date_to=${p.applied.to}&group=${appliedGroup}`}
      subtitle="إجمالي المبيعات مجمّعة بالشهر أو باليوم"
      filters={
        <div className="form-grid-inline">
          <label className="field">
            <span>من</span>
            <DateInput value={p.dateFrom} onChange={p.setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={p.dateTo} onChange={p.setDateTo} />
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
        <ReportEmpty from={p.applied.from} to={p.applied.to} />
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
                    <td>{fmtMoney(r.total)}</td>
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
  // عمود كل خلاياه «—» لا يحمل معلومة (مخزن غير مسند، حد إعادة طلب غير
  // مضبوط، منتج غير منخفض): نخفيه بدل صفوف شرطات بلا معنى.
  const stockRows = rep.data?.rows ?? [];
  const stockCols = {
    sku: stockRows.some((r) => Boolean(r.sku)),
    branch: stockRows.some((r) => Boolean(r.branch_name)),
    warehouse: stockRows.some((r) => Boolean(r.warehouse_name)),
    reorder: stockRows.some((r) => r.reorder_level != null),
    low: stockRows.some((r) => Boolean(r.low_stock)),
  };
  return (
    <ReportShell
      title="تقرير المخزون"
      exportUrl={`/reports/stock/?company=${companyId}${appliedBranch ? `&branch=${appliedBranch}` : ""}`}
      subtitle="قيمة المخزون حسب المنتج والفرع والمخزن"
      filters={
        <div className="form-grid-inline">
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
                  <th>المنتج</th>
                  {stockCols.sku && <th>الكود</th>}
                  {stockCols.branch && <th>الفرع</th>}
                  {stockCols.warehouse && <th>المخزن</th>}
                  <th>كمية المخزن</th><th>إجمالي الفرع</th><th>التكلفة</th><th>القيمة</th>
                  {stockCols.reorder && <th>حد إعادة الطلب</th>}
                  {stockCols.low && <th>الحالة</th>}
                </tr>
              </thead>
              <tbody>
                {(rep.data?.rows ?? []).map((r, i) => (
                  <tr key={`${r.product_id ?? r.product_name}-${r.branch_id ?? ""}-${r.warehouse_id ?? "none"}-${i}`}>
                    <td>{r.product_name}</td>
                    {stockCols.sku && <td>{r.sku ?? "—"}</td>}
                    {stockCols.branch && <td>{r.branch_name ?? "—"}</td>}
                    {stockCols.warehouse && (
                      <td>{r.warehouse_name ? `${r.warehouse_name}${r.warehouse_code ? ` (${r.warehouse_code})` : ""}` : "—"}</td>
                    )}
                    <td>{r.quantity}</td>
                    <td>{r.branch_quantity ?? r.quantity}</td>
                    <td>{fmtMoney(r.unit_cost)}</td>
                    <td>{fmtMoney(r.value)}</td>
                    {stockCols.reorder && <td>{r.reorder_level ?? "—"}</td>}
                    {stockCols.low && <td>{r.low_stock ? <span className="badge badge-off">منخفض</span> : "—"}</td>}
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
