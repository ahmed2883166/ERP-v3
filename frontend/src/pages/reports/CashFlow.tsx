// قائمة التدفقات النقدية بسنة المقارنة (المرحلة 7 — من النواة).
// الطريقة المباشرة من القيود المرحّلة على حسابات النقدية (1000، 1010):
// تشغيلية / استثمارية / تمويلية، مع تحقق رصيد أول + صافي = رصيد آخر.
import { Fragment, useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { useCompanyHeader } from "../../components/PrintPreview";
import { ReportPrintHost, useReportPrint } from "../../components/reportPrintHost";
import { StatementSheet } from "../../components/StatementSheet";
import { cashFlowRows } from "../../components/statementRows";
import { fmtDateArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { fmtPct as fmtPctShared } from "./format";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY, todayISO } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface CashFlowItem {
  code: string;
  name: string;
  inflows: string;
  outflows: string;
  net: string;
}

interface CashFlowSection {
  inflows: string;
  outflows: string;
  net: string;
  /** بنود القسم: التدفق مجمّعًا على حساب المقابل (٢ يناير). */
  items?: CashFlowItem[];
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
  return fmtPctShared(v);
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
  const print = useReportPrint();
  // ترويسة الورقة تُجلب مع فتح الشاشة لا وقت الطباعة.
  const printHeader = useCompanyHeader(true);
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
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo, year: compareYear })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="التدفقات — الفترة الحالية">
        <ReportToolbar
          path="/reports/cash-flow/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}&compare_year=${applied.year}`}
          disabled={!rep.data}
          onPrint={print.start}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !rep.data || !cur ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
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
                    <Fragment key={s.key}>
                      <tr>
                        <td>
                          <strong>{s.label}</strong>
                        </td>
                        <td className="num">{fmtMoney(cur[s.key].inflows)}</td>
                        <td className="num">{fmtMoney(cur[s.key].outflows)}</td>
                        <td className="num">{fmtMoney(cur[s.key].net)}</td>
                      </tr>
                      {/* بنود القسم: بند لكل حساب مقابل بمبلغه الصافي — بدل
                          وارد/صادر مجمّعين بس (طلب ٢ يناير). */}
                      {(cur[s.key].items ?? []).map((item) => (
                        <tr key={`${s.key}-${item.code}`}>
                          <td style={{ paddingInlineStart: "1.5rem" }}>{item.name}</td>
                          <td className="num">{item.inflows === "0.00" ? "—" : fmtMoney(item.inflows)}</td>
                          <td className="num">{item.outflows === "0.00" ? "—" : fmtMoney(item.outflows)}</td>
                          <td className="num">{fmtMoney(item.net)}</td>
                        </tr>
                      ))}
                    </Fragment>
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
                    <td className="num">{fmtMoney(cur.opening_cash)}</td>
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
          <EmptyState title="لا توجد بيانات." />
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
                      <td className="num">{fmtMoney(rep.data!.comparison[s.key].current)}</td>
                      <td className="num">{fmtMoney(rep.data!.comparison[s.key].prior)}</td>
                      <td className="num">{fmtMoney(rep.data!.comparison[s.key].variance)}</td>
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
                    <td className="num">{fmtMoney(rep.data.comparison.net_cash_flow.prior)}</td>
                    <td className="num">{fmtMoney(rep.data.comparison.net_cash_flow.variance)}</td>
                    <td>{fmtPct(rep.data.comparison.net_cash_flow.change_pct)}</td>
                  </tr>
                  <tr>
                    <td>
                      <strong>رصيد النقدية آخر الفترة</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(rep.data.comparison.closing_cash.current)}</strong>
                    </td>
                    <td className="num">{fmtMoney(rep.data.comparison.closing_cash.prior)}</td>
                    <td className="num">{fmtMoney(rep.data.comparison.closing_cash.variance)}</td>
                    <td>{fmtPct(rep.data.comparison.closing_cash.change_pct)}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>

      {print.printing && rep.data && (
        <ReportPrintHost paper="a4" onDone={print.stop}>
          <StatementSheet
            title="قائمة التدفقات النقدية"
            header={{
              companyName: printHeader?.name,
              logo: printHeader?.logo,
              address: printHeader?.address,
              taxNumber: printHeader?.tax_number,
              phone: printHeader?.phone,
              email: printHeader?.email,
            }}
            period={`الفترة من ${fmtDateDMY(rep.data.date_from)} إلى ${fmtDateDMY(rep.data.date_to)}`}
            printDate={fmtDateArLong(todayISO())}
            columns={[
              { label: "البيان" },
              { label: "الفترة الحالية", numeric: true },
              ...(rep.data.prior ? [{ label: "الفترة السابقة", numeric: true }] : []),
            ]}
            rows={cashFlowRows(rep.data.current, rep.data.prior ?? null)}
            note={rep.data.current.method}
            footerNote="قائمة التدفقات النقدية"
          />
        </ReportPrintHost>
      )}
    </div>
  );
}
