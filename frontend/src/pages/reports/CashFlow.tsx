// قائمة التدفقات النقدية بسنة المقارنة (المرحلة 7 — من النواة).
// الطريقة المباشرة من القيود المرحّلة على حسابات النقدية (1000، 1010):
// تشغيلية / استثمارية / تمويلية، مع تحقق رصيد أول + صافي = رصيد آخر.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY } from "../../dates";

interface CashFlowSection {
  inflows: string;
  outflows: string;
  net: string;
}

interface CashFlowData {
  date_from: string;
  date_to: string;
  method: string;
  operating: CashFlowSection;
  investing: CashFlowSection;
  financing: CashFlowSection;
  net_cash_flow: string;
  opening_cash: string;
  closing_cash: string;
  check_difference: string;
}

interface ComparisonLine {
  current: string;
  prior: string;
  variance: string;
  change_pct: string | null;
}

interface CashFlowComparison {
  date_from: string;
  date_to: string;
  compare_year: number;
  prior_date_from: string;
  prior_date_to: string;
  current: CashFlowData;
  prior: CashFlowData;
  comparison: Record<string, ComparisonLine>;
}

type CashSectionKey = "operating" | "investing" | "financing";

const SECTIONS: { key: CashSectionKey; label: string }[] = [
  { key: "operating", label: "التدفقات التشغيلية" },
  { key: "investing", label: "التدفقات الاستثمارية" },
  { key: "financing", label: "التدفقات التمويلية" },
];

function fmtPct(v: string | null): string {
  if (v == null) return "—";
  const n = parseFloat(v);
  if (Number.isNaN(n)) return "—";
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
}

export function CashFlowPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const thisYear = new Date().getFullYear();
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [compareYear, setCompareYear] = useState(thisYear - 1);
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
    year: thisYear - 1,
  });
  const [showPrint, setShowPrint] = useState(false);
  const rep = useLoad<CashFlowComparison>(
    () =>
      apiGet<CashFlowComparison>(
        `/reports/cash-flow/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`,
      ),
    [companyId, applied.from, applied.to, applied.year],
  );
  const cur = rep.data?.current;
  const checkOk = cur ? parseFloat(cur.check_difference) === 0 : false;
  return (
    <div>
      <PageHeader
        title="التدفقات النقدية"
        subtitle="الطريقة المباشرة — مقابل نفس الفترة في سنة المقارنة"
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
              path="/reports/cash-flow/"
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
          </div>
        </div>
      </Card>
      <Card title="التدفقات — الفترة الحالية">
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !rep.data || !cur ? (
          <p className="muted">لا توجد بيانات.</p>
        ) : (
          <>
            <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
              <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
                طباعة التقرير
              </button>
            </div>
            <p className="muted">{cur.method}</p>
            {checkOk ? (
              <div className="success-box">التحقق سليم: رصيد أول الفترة + صافي التدفق = رصيد آخر الفترة.</div>
            ) : (
              <ErrorBox message={`فرق التحقق ${fmtMoney(cur.check_difference)} — راجع القيود`} />
            )}
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>البند</th>
                    <th>وارد</th>
                    <th>صادر</th>
                    <th>الصافي</th>
                  </tr>
                </thead>
                <tbody>
                  {SECTIONS.map((s) => (
                    <tr key={s.key}>
                      <td>{s.label}</td>
                      <td>{fmtMoney(cur[s.key].inflows)}</td>
                      <td>{fmtMoney(cur[s.key].outflows)}</td>
                      <td>{fmtMoney(cur[s.key].net)}</td>
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <strong>صافي التدفق النقدي</strong>
                    </td>
                    <td colSpan={2}>—</td>
                    <td>
                      <strong>{fmtMoney(cur.net_cash_flow)}</strong>
                    </td>
                  </tr>
                  <tr>
                    <td>رصيد النقدية أول الفترة</td>
                    <td colSpan={2}>—</td>
                    <td>{fmtMoney(cur.opening_cash)}</td>
                  </tr>
                  <tr>
                    <td>
                      <strong>رصيد النقدية آخر الفترة</strong>
                    </td>
                    <td colSpan={2}>—</td>
                    <td>
                      <strong>{fmtMoney(cur.closing_cash)}</strong>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>
      <Card title="المقارنة مع سنة المقارنة">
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
                    <th>البند</th>
                    <th>الحالي</th>
                    <th>السابق</th>
                    <th>الفرق</th>
                    <th>التغير %</th>
                  </tr>
                </thead>
                <tbody>
                  {SECTIONS.map((s) => (
                    <tr key={s.key}>
                      <td>{s.label}</td>
                      <td>{fmtMoney(rep.data!.comparison[s.key].current)}</td>
                      <td>{fmtMoney(rep.data!.comparison[s.key].prior)}</td>
                      <td>{fmtMoney(rep.data!.comparison[s.key].variance)}</td>
                      <td>{fmtPct(rep.data!.comparison[s.key].change_pct)}</td>
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <strong>صافي التدفق النقدي</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(rep.data.comparison.net_cash_flow.current)}</strong>
                    </td>
                    <td>{fmtMoney(rep.data.comparison.net_cash_flow.prior)}</td>
                    <td>{fmtMoney(rep.data.comparison.net_cash_flow.variance)}</td>
                    <td>{fmtPct(rep.data.comparison.net_cash_flow.change_pct)}</td>
                  </tr>
                  <tr>
                    <td>
                      <strong>رصيد النقدية آخر الفترة</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(rep.data.comparison.closing_cash.current)}</strong>
                    </td>
                    <td>{fmtMoney(rep.data.comparison.closing_cash.prior)}</td>
                    <td>{fmtMoney(rep.data.comparison.closing_cash.variance)}</td>
                    <td>{fmtPct(rep.data.comparison.closing_cash.change_pct)}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>

      {showPrint && rep.data && (
        <ReportPrint
          docType="cash_flow"
          title="قائمة التدفقات النقدية"
          period={fmtPeriodArLong(rep.data.date_from, rep.data.date_to)}
          note={rep.data.current.method}
          sections={[
            {
              columns: ["البند", "وارد", "صادر", "الصافي"],
              rows: [
                ["التدفقات التشغيلية", fmtMoney(rep.data.current.operating.inflows), fmtMoney(rep.data.current.operating.outflows), fmtMoney(rep.data.current.operating.net)],
                ["التدفقات الاستثمارية", fmtMoney(rep.data.current.investing.inflows), fmtMoney(rep.data.current.investing.outflows), fmtMoney(rep.data.current.investing.net)],
                ["التدفقات التمويلية", fmtMoney(rep.data.current.financing.inflows), fmtMoney(rep.data.current.financing.outflows), fmtMoney(rep.data.current.financing.net)],
                ["رصيد النقدية أول الفترة", "", "", fmtMoney(rep.data.current.opening_cash)],
                ["رصيد النقدية آخر الفترة", "", "", fmtMoney(rep.data.current.closing_cash)],
              ],
              totalRow: ["صافي التدفق النقدي", "", "", fmtMoney(rep.data.current.net_cash_flow)],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
