// لوحة «ميزان المراجعة — مقارنة بسنة سابقة».
//
// كانت شاشة مستقلة (`/reports/trial-balance-comparison`)؛ اتشالت (٢٧/١٢)
// وبقت خيارًا جوه شاشة «ميزان المراجعة» نفسها: نفس الـAPI
// (`/reports/trial-balance/?compare_year=`) ونفس الأعمدة (مدين/دائن/الرصيد
// ثم سابق/سابق/سابق ثم الفرق) ونفس الطباعة — مالك واحد للميزان.
import { useRef } from "react";
import { apiGet, fmtMoney } from "../api";
import { Card, ErrorBox, Loading, useLoad } from "../components/ui";
import { EmptyState } from "../components/EmptyState";
import { useNumericColumns } from "../numeric-columns";
import { fmtDateDMY } from "../dates";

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

export function TrialBalanceComparePanel({
  companyId,
  dateFrom,
  dateTo,
  compareYear,
}: {
  companyId: number | null;
  dateFrom: string;
  dateTo: string;
  compareYear: number;
}) {
  const rep = useLoad<TrialBalanceComparison>(
    () =>
      apiGet<TrialBalanceComparison>(
        `/reports/trial-balance/?company=${companyId}&date_from=${dateFrom}&date_to=${dateTo}&compare_year=${compareYear}`,
      ),
    [companyId, dateFrom, dateTo, compareYear],
  );
  // سنة المقارنة قد تكون بلا بيانات: الـAPI يرسل «0.00» لا null، فالصفر هنا فراغ.
  const hasPrior = (rep.data?.rows ?? []).some(
    (row) => Number(row.prior_debit) || Number(row.prior_credit) || Number(row.prior_balance),
  );
  const wrapRef = useRef<HTMLDivElement>(null);
  const numCellRef = useRef<HTMLTableCellElement>(null);
  const number = (value: string | number | null | undefined) => Number(value) || 0;
  const numericValues = (rep.data?.rows ?? []).flatMap((row) => [
    number(row.debit),
    number(row.credit),
    number(row.balance),
    number(row.prior_debit),
    number(row.prior_credit),
    number(row.prior_balance),
    number(row.variance),
  ]);
  const { nameWidth, numWidth, compact, money } = useNumericColumns({
    wrapRef,
    cellRef: numCellRef,
    values: numericValues,
    fixedWidths: [],
    minName: 104,
  });
  const fmt = (value: string | number | null | undefined) => money(number(value));

  return (
    <Card title={`ميزان المراجعة — مقارنة بسنة ${compareYear}`}>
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
              لا توجد بيانات لسنة المقارنة — أعمدة «سابق» و«الفرق» تُعرض «—» وتظهر تلقائيًا عند
              توفر بيانات السنة السابقة.
            </p>
          )}
          <div className="table-wrap" ref={wrapRef}>
            <table className="table trial-balance-table">
              <colgroup>
                <col style={{ width: nameWidth }} />
                {Array.from({ length: 7 }).map((_, index) => (
                  <col key={index} style={{ width: numWidth }} />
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
                {rep.data.rows.map((row) => (
                  <tr key={row.code}>
                    <td>
                      {row.account}
                      <span className="cell-name__secondary">{row.code}</span>
                    </td>
                    <td className="num" ref={numCellRef} title={fmtMoney(row.debit)}>{fmt(row.debit)}</td>
                    <td className="num" title={fmtMoney(row.credit)}>{fmt(row.credit)}</td>
                    <td className="num" title={fmtMoney(row.balance)}>{fmt(row.balance)}</td>
                    <td className="num">{hasPrior ? fmt(row.prior_debit) : "—"}</td>
                    <td className="num">{hasPrior ? fmt(row.prior_credit) : "—"}</td>
                    <td className="num">{hasPrior ? fmt(row.prior_balance) : "—"}</td>
                    <td className="num">{hasPrior ? fmt(row.variance) : "—"}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td colSpan={2}>
                    <strong>الإجمالي</strong>
                  </td>
                  <td className="num">
                    <strong>{fmt(rep.data.totals.debit)}</strong>
                  </td>
                  <td className="num">
                    <strong>{fmt(rep.data.totals.credit)}</strong>
                  </td>
                  <td className="num">—</td>
                  <td className="num">
                    <strong>{hasPrior ? fmt(rep.data.totals.prior_debit) : "—"}</strong>
                  </td>
                  <td className="num">
                    <strong>{hasPrior ? fmt(rep.data.totals.prior_credit) : "—"}</strong>
                  </td>
                  <td className="num" colSpan={2}>—</td>
                </tr>
              </tfoot>
            </table>
          </div>
          {compact && (
            <p className="muted" style={{ marginTop: "0.5rem" }}>
              الأرقام الطويلة معروضة مختصرة (مليار / مليون / ألف) عشان تدخل الشاشة — الرقم الكامل
              بيظهر عند الوقوف عليه بالماوس، وفي الطباعة.
            </p>
          )}
        </>
      )}
    </Card>
  );
}
