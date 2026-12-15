// قائمة التدفقات النقدية بالطريقة غير المباشرة — جنب القائمة المباشرة.
// تبدأ بصافي الربح، ثم التسويات غير النقدية وتغير رأس المال العامل، ثم
// الاستثمارية والتمويلية من القائمة المباشرة، وأي فرق يظهر كسطر «فروق غير
// مصنفة» بقيمته كما هي ولا يُقرَّب إلى صفر.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface Line {
  key: string;
  label: string;
  amount: string;
}

interface WorkingCapitalLine extends Line {
  change: string;
}

interface Section {
  inflows?: string;
  outflows?: string;
  net: string;
}

interface CashFlowIndirectData {
  date_from: string;
  date_to: string;
  method: string;
  net_income: string;
  adjustments: Line[];
  adjustments_total: string;
  working_capital: WorkingCapitalLine[];
  working_capital_total: string;
  operating: Section;
  investing: Section;
  financing: Section;
  transfers: { net: string };
  unclassified: string;
  difference: string;
  reconciles: boolean;
  net_cash_flow: string;
  direct_net_cash_flow: string;
  opening_cash: string;
  closing_cash: string;
}

function Amount({ value }: { value: string }) {
  const n = parseFloat(value);
  const cls = n < 0 ? "num" : "num";
  return (
    <td className={cls} dir="ltr">
      {fmtMoney(value)}
    </td>
  );
}

export function CashFlowIndirectPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const [showPrint, setShowPrint] = useState(false);

  const rep = useLoad<CashFlowIndirectData>(
    () =>
      apiGet<CashFlowIndirectData>(
        `/reports/cash-flow-indirect/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to],
  );
  const data = rep.data;
  const exportQuery = `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`;

  return (
    <div>
      <PageHeader
        title="التدفقات النقدية — غير المباشرة"
        subtitle="من صافي الربح إلى النقد: التسويات غير النقدية وتغير رأس المال العامل، مع مطابقة القائمة المباشرة"
      />
      <Card title="الفترة">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="القائمة">
        <ReportToolbar
          path="/reports/cash-flow-indirect/"
          query={exportQuery}
          disabled={!data}
          onPrint={() => setShowPrint(true)}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !data ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <p className="muted">{data.method}</p>
            {!data.reconciles && (
              <div className="notice-box">
                الطريقتان لا تتطابقان: فرق {fmtMoney(data.difference)} يظهر في سطر «فروق غير
                مصنفة» أسفل القائمة ولا يُوزَّع على البنود.
              </div>
            )}
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>البند</th>
                    <th className="num">المبلغ</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>
                      <strong>صافي الربح</strong>
                    </td>
                    <Amount value={data.net_income} />
                  </tr>
                  <tr>
                    <td colSpan={2} className="muted">
                      التسويات غير النقدية
                    </td>
                  </tr>
                  {data.adjustments.map((row) => (
                    <tr key={row.key}>
                      <td>{row.label}</td>
                      <Amount value={row.amount} />
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <strong>إجمالي التسويات غير النقدية</strong>
                    </td>
                    <Amount value={data.adjustments_total} />
                  </tr>
                  <tr>
                    <td colSpan={2} className="muted">
                      التغير في رأس المال العامل
                    </td>
                  </tr>
                  {data.working_capital.map((row) => (
                    <tr key={row.key}>
                      <td>{row.label}</td>
                      <Amount value={row.amount} />
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <strong>إجمالي التغير في رأس المال العامل</strong>
                    </td>
                    <Amount value={data.working_capital_total} />
                  </tr>
                  <tr>
                    <td>
                      <strong>صافي التدفقات التشغيلية</strong>
                    </td>
                    <Amount value={data.operating.net} />
                  </tr>
                  <tr>
                    <td>
                      <strong>صافي التدفقات الاستثمارية</strong>
                    </td>
                    <Amount value={data.investing.net} />
                  </tr>
                  <tr>
                    <td>
                      <strong>صافي التدفقات التمويلية</strong>
                    </td>
                    <Amount value={data.financing.net} />
                  </tr>
                  <tr>
                    <td>تحويلات بين الفروع (صافي)</td>
                    <Amount value={data.transfers.net} />
                  </tr>
                  <tr>
                    <td>
                      فروق غير مصنفة{" "}
                      {data.reconciles ? (
                        <StatusBadge tone="green">لا يوجد فرق</StatusBadge>
                      ) : (
                        <StatusBadge tone="red">فرق بين الطريقتين</StatusBadge>
                      )}
                    </td>
                    <Amount value={data.unclassified} />
                  </tr>
                  <tr>
                    <td>
                      <strong>صافي التغير في النقدية (غير المباشرة)</strong>
                    </td>
                    <Amount value={data.net_cash_flow} />
                  </tr>
                  <tr>
                    <td>صافي التغير في النقدية (المباشرة)</td>
                    <Amount value={data.direct_net_cash_flow} />
                  </tr>
                  <tr>
                    <td>رصيد النقدية أول الفترة</td>
                    <Amount value={data.opening_cash} />
                  </tr>
                  <tr>
                    <td>رصيد النقدية آخر الفترة</td>
                    <Amount value={data.closing_cash} />
                  </tr>
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>
      {showPrint && data && (
        <ReportPrint
          docType="cash_flow_indirect"
          title="قائمة التدفقات النقدية — الطريقة غير المباشرة"
          period={fmtPeriodArLong(data.date_from, data.date_to)}
          note={
            data.reconciles
              ? "الطريقتان متطابقتان: صافي التغير في النقدية واحد."
              : `فرق غير مصنف بين الطريقتين: ${fmtMoney(data.difference)} — معروض كما هو.`
          }
          sections={[
            {
              title: "من صافي الربح إلى النقد التشغيلي",
              columns: ["البند", "المبلغ"],
              rows: [
                ["صافي الربح", fmtMoney(data.net_income)],
                ...data.adjustments.map((row) => [row.label, fmtMoney(row.amount)]),
                ["إجمالي التسويات غير النقدية", fmtMoney(data.adjustments_total)],
                ...data.working_capital.map((row) => [row.label, fmtMoney(row.amount)]),
                ["إجمالي التغير في رأس المال العامل", fmtMoney(data.working_capital_total)],
                ["صافي التدفقات التشغيلية", fmtMoney(data.operating.net)],
              ],
              totalRow: ["صافي التدفقات التشغيلية", fmtMoney(data.operating.net)],
            },
            {
              title: "الاستثمارية والتمويلية والمطابقة",
              columns: ["البند", "المبلغ"],
              rows: [
                ["صافي التدفقات الاستثمارية", fmtMoney(data.investing.net)],
                ["صافي التدفقات التمويلية", fmtMoney(data.financing.net)],
                ["تحويلات بين الفروع (صافي)", fmtMoney(data.transfers.net)],
                ["فروق غير مصنفة", fmtMoney(data.unclassified)],
                ["صافي التغير في النقدية (غير المباشرة)", fmtMoney(data.net_cash_flow)],
                ["صافي التغير في النقدية (المباشرة)", fmtMoney(data.direct_net_cash_flow)],
                ["رصيد النقدية أول الفترة", fmtMoney(data.opening_cash)],
                ["رصيد النقدية آخر الفترة", fmtMoney(data.closing_cash)],
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
