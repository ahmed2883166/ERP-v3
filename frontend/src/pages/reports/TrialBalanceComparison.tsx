// ميزان المراجعة بسنة المقارنة (المرحلة 7 — من النواة).
// كل حساب بسطريه الحالي والسابق + الفرق، مع إجماليات الطرفين.
import { useRef, useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { useNumericColumns } from "../../numeric-columns";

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
  // الفترة من الرابط إن وُجدت (وصول من ميزان المراجعة العادي)، وإلا الشهر الحالي.
  const urlParams = new URLSearchParams(window.location.search);
  const linkedFrom = urlParams.get("date_from") ?? "";
  const linkedTo = urlParams.get("date_to") ?? "";
  const initialFrom = linkedFrom || monthStart();
  const initialTo = linkedTo || today();
  const [dateFrom, setDateFrom] = useState(initialFrom);
  const [dateTo, setDateTo] = useState(initialTo);
  const [compareYear, setCompareYear] = useState(thisYear - 1);
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({
    from: initialFrom,
    to: initialTo,
    year: thisYear - 1,
  });
  const rep = useLoad<TrialBalanceComparison>(
    () =>
      apiGet<TrialBalanceComparison>(
        `/reports/trial-balance/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`,
      ),
    [companyId, applied.from, applied.to, applied.year],
  );
  // سنة المقارنة قد تكون بلا بيانات: الـAPI يرسل «0.00» لا null، فالصفر هنا فراغ.
  const hasPrior = (rep.data?.rows ?? []).some(
    (r) => Number(r.prior_debit) || Number(r.prior_credit) || Number(r.prior_balance),
  );
  // الأرقام المالية لا تُقصّ: عرض العمود من أطول رقم فعلي، وإلا صيغة مختصرة.
  const wrapRef = useRef<HTMLDivElement>(null);
  const numCellRef = useRef<HTMLTableCellElement>(null);
  const number = (value: string | number | null | undefined) => Number(value) || 0;
  const numericValues = (rep.data?.rows ?? []).flatMap((r) => [
    number(r.debit),
    number(r.credit),
    number(r.balance),
    number(r.prior_debit),
    number(r.prior_credit),
    number(r.prior_balance),
    number(r.variance),
  ]);
  if (rep.data?.totals) {
    numericValues.push(
      number(rep.data.totals.debit),
      number(rep.data.totals.credit),
      number(rep.data.totals.prior_debit),
      number(rep.data.totals.prior_credit),
    );
  }
  const { nameWidth, numWidth, compact, money } = useNumericColumns({
    wrapRef,
    cellRef: numCellRef,
    values: numericValues,
    fixedWidths: [], // الكود نزل سطرًا ثانويًا تحت الحساب
    minName: 104,
  });
  const fmt = (value: string | number | null | undefined) => money(number(value));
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
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo, year: compareYear })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الميزان">
        <ReportToolbar
          path="/reports/trial-balance/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`}
          disabled={!rep.data}
          onPrint={() => setShowPrint(true)}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !rep.data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <p className="muted">
              الفترة: {fmtDateDMY(rep.data.date_from)} ← {fmtDateDMY(rep.data.date_to)} — تقارن بـ{" "}
              {fmtDateDMY(rep.data.prior_date_from)} ← {fmtDateDMY(rep.data.prior_date_to)}
            </p>
            {!hasPrior && (
              <p className="muted">
                لا توجد بيانات لسنة المقارنة — أعمدة «سابق» و«الفرق» تُعرض «—»
                وتظهر تلقائيًا عند توفر بيانات السنة السابقة.
              </p>
            )}
            <div className="table-wrap" ref={wrapRef}>
              <table className="table trial-balance-table">
                <colgroup>
                  <col style={{ width: nameWidth }} />
                  {Array.from({ length: 7 }).map((_, i) => (
                    <col key={i} style={{ width: numWidth }} />
                  ))}
                </colgroup>
                <thead>
                  <tr>
                    <th>الحساب</th>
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
                      <td>
                        {r.account}
                        {/* الكود سطرًا ثانويًا: عموده (5.75rem) كان يخرج الجدول
                            102px عن الحاوية عند 1024. */}
                        <span className="cell-name__secondary">{r.code}</span>
                      </td>
                      <td className="num" ref={numCellRef} title={fmtMoney(r.debit)}>{fmt(r.debit)}</td>
                      <td className="num" title={fmtMoney(r.credit)}>{fmt(r.credit)}</td>
                      <td className="num" title={fmtMoney(r.balance)}>{fmt(r.balance)}</td>
                      <td className="num" title={hasPrior ? fmtMoney(r.prior_debit) : undefined}>{hasPrior ? fmt(r.prior_debit) : "—"}</td>
                      <td className="num" title={hasPrior ? fmtMoney(r.prior_credit) : undefined}>{hasPrior ? fmt(r.prior_credit) : "—"}</td>
                      <td className="num" title={hasPrior ? fmtMoney(r.prior_balance) : undefined}>{hasPrior ? fmt(r.prior_balance) : "—"}</td>
                      <td className="num" title={hasPrior ? fmtMoney(r.variance) : undefined}>{hasPrior ? fmt(r.variance) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={2}>
                      <strong>الإجمالي</strong>
                    </td>
                    <td className="num" title={fmtMoney(rep.data.totals.debit)}>
                      <strong>{fmt(rep.data.totals.debit)}</strong>
                    </td>
                    <td className="num" title={fmtMoney(rep.data.totals.credit)}>
                      <strong>{fmt(rep.data.totals.credit)}</strong>
                    </td>
                    <td className="num">—</td>
                    <td className="num" title={hasPrior ? fmtMoney(rep.data.totals.prior_debit) : undefined}>
                      <strong>{hasPrior ? fmt(rep.data.totals.prior_debit) : "—"}</strong>
                    </td>
                    <td className="num" title={hasPrior ? fmtMoney(rep.data.totals.prior_credit) : undefined}>
                      <strong>{hasPrior ? fmt(rep.data.totals.prior_credit) : "—"}</strong>
                    </td>
                    <td className="num" colSpan={2}>—</td>
                  </tr>
                </tfoot>
              </table>
            </div>
            {compact && (
              <p className="muted" style={{ marginTop: "0.5rem" }}>
                الأرقام الطويلة معروضة مختصرة (مليار / مليون / ألف) عشان تدخل
                الشاشة — الرقم الكامل بيظهر عند الوقوف عليه بالماوس، وفي الطباعة.
              </p>
            )}
          </>
        )}
      </Card>
      {showPrint && rep.data && (
        <ReportPrint
          docType="trial_balance"
          title={`ميزان المراجعة — مقارنة سنة ${rep.data.compare_year}`}
          period={fmtPeriodArLong(rep.data.date_from, rep.data.date_to)}
          note={`عمود «سابق» يقارن بفترة ${fmtPeriodArLong(rep.data.prior_date_from, rep.data.prior_date_to)}`}
          paper="a4-landscape"
          sections={[
            {
              columns: ["الحساب", "الكود", "مدين", "دائن", "الرصيد", "مدين سابق", "دائن سابق", "رصيد سابق", "الفرق"],
              rows: rep.data.rows.map((r) => [
                r.account,
                r.code,
                fmtMoney(r.debit),
                fmtMoney(r.credit),
                fmtMoney(r.balance),
                fmtMoney(r.prior_debit),
                fmtMoney(r.prior_credit),
                fmtMoney(r.prior_balance),
                fmtMoney(r.variance),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                fmtMoney(rep.data.totals.debit),
                fmtMoney(rep.data.totals.credit),
                "",
                fmtMoney(rep.data.totals.prior_debit),
                fmtMoney(rep.data.totals.prior_credit),
                "",
                "",
              ],
              numericFrom: 2,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
