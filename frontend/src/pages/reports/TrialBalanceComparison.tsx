// ميزان المراجعة بسنة المقارنة (المرحلة 7 — من النواة).
// كل حساب بسطريه الحالي والسابق + الفرق، مع إجماليات الطرفين.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { PrintPreview } from "../../components/PrintPreview";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";

interface TrialBalanceRow {
  account: string;
  code: string;
  kind: string;
  debit: string;
  credit: string;
  balance: string;
  prior_debit: string;
  prior_credit: string;
  prior_balance: string;
  variance: string;
}

interface TrialBalanceComparison {
  date_from: string | null;
  date_to: string;
  compare_year: number;
  prior_date_from: string | null;
  prior_date_to: string;
  rows: TrialBalanceRow[];
  totals: {
    debit: string;
    credit: string;
    prior_debit: string;
    prior_credit: string;
  };
}

export function TrialBalanceComparisonPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const thisYear = new Date().getFullYear();
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [compareYear, setCompareYear] = useState(thisYear - 1);
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
    year: thisYear - 1,
  });
  const rep = useLoad<TrialBalanceComparison>(
    () =>
      apiGet<TrialBalanceComparison>(
        `/reports/trial-balance/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`,
      ),
    [companyId, applied.from, applied.to, applied.year],
  );
  return (
    <div>
      <PageHeader
        title="ميزان المراجعة — مقارنة"
        subtitle="كل حساب برصيده الحالي والسابق والفرق بينهما"
      />
      <Card title="الفترة وسنة المقارنة">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <label className="field">
            <span>سنة المقارنة</span>
            <input
              type="number"
              value={compareYear}
              min={1900}
              max={2100}
              onChange={(e) => setCompareYear(parseInt(e.target.value, 10) || compareYear)}
            />
          </label>
          <div className="form-actions">
            <ReportExport
              path="/reports/trial-balance/"
              query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`}
              disabled={!rep.data}
            />
            <button
              className="btn btn-primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo, year: compareYear })}
            >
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
      </Card>
      <Card title="الميزان">
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !rep.data ? (
          <p className="muted">لا توجد بيانات.</p>
        ) : (
          <>
            <p className="muted">
              الفترة: {fmtDateDMY(rep.data.date_from)} ← {fmtDateDMY(rep.data.date_to)} — تقارن بـ{" "}
              {fmtDateDMY(rep.data.prior_date_from)} ← {fmtDateDMY(rep.data.prior_date_to)}
            </p>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الحساب</th>
                    <th>الكود</th>
                    <th>مدين</th>
                    <th>دائن</th>
                    <th>الرصيد</th>
                    <th>مدين سابق</th>
                    <th>دائن سابق</th>
                    <th>رصيد سابق</th>
                    <th>الفرق</th>
                  </tr>
                </thead>
                <tbody>
                  {rep.data.rows.map((r) => (
                    <tr key={r.code}>
                      <td>{r.account}</td>
                      <td>{r.code}</td>
                      <td>{fmtMoney(r.debit)}</td>
                      <td>{fmtMoney(r.credit)}</td>
                      <td>{fmtMoney(r.balance)}</td>
                      <td>{fmtMoney(r.prior_debit)}</td>
                      <td>{fmtMoney(r.prior_credit)}</td>
                      <td>{fmtMoney(r.prior_balance)}</td>
                      <td>{fmtMoney(r.variance)}</td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={2}>
                      <strong>الإجمالي</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(rep.data.totals.debit)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(rep.data.totals.credit)}</strong>
                    </td>
                    <td>—</td>
                    <td>
                      <strong>{fmtMoney(rep.data.totals.prior_debit)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(rep.data.totals.prior_credit)}</strong>
                    </td>
                    <td colSpan={2}>—</td>
                  </tr>
                </tfoot>
              </table>
            </div>
          </>
        )}
      </Card>
      {showPrint && rep.data && (
        <PrintPreview
          docType="trial_balance"
          title={`ميزان المراجعة — ${fmtDateDMY(rep.data.date_from)} ← ${fmtDateDMY(rep.data.date_to)} (مقارنة ${rep.data.compare_year})`}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          totals={[
            { label: "إجمالي مدين", value: fmtMoney(rep.data.totals.debit) },
            { label: "إجمالي دائن", value: fmtMoney(rep.data.totals.credit) },
            { label: "مدين سابق", value: fmtMoney(rep.data.totals.prior_debit) },
            { label: "دائن سابق", value: fmtMoney(rep.data.totals.prior_credit) },
          ]}
          onClose={() => setShowPrint(false)}
        >
          <table>
            <thead>
              <tr>
                <th>الحساب</th>
                <th>الكود</th>
                <th>مدين</th>
                <th>دائن</th>
                <th>الرصيد</th>
                <th>مدين سابق</th>
                <th>دائن سابق</th>
                <th>رصيد سابق</th>
                <th>الفرق</th>
              </tr>
            </thead>
            <tbody>
              {rep.data.rows.map((r) => (
                <tr key={r.code}>
                  <td>{r.account}</td>
                  <td>{r.code}</td>
                  <td>{fmtMoney(r.debit)}</td>
                  <td>{fmtMoney(r.credit)}</td>
                  <td>{fmtMoney(r.balance)}</td>
                  <td>{fmtMoney(r.prior_debit)}</td>
                  <td>{fmtMoney(r.prior_credit)}</td>
                  <td>{fmtMoney(r.prior_balance)}</td>
                  <td>{fmtMoney(r.variance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </PrintPreview>
      )}
    </div>
  );
}
