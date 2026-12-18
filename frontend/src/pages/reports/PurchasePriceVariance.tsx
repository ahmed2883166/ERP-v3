// انحراف أسعار الشراء: سعر كل بند في أمر شراء مقابل آخر سعر شراء مسجَّل
// لنفس المنتج قبل تاريخ الأمر — الفرق % لكل بند ومتوسط لكل صنف.
// قراءة فقط، والفترة والفرع يحددان نطاق المقارنة.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { fmtDateDMY } from "../../dates";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { fmtPct as fmtPctShared } from "./format";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface VarianceRow {
  order_number: string;
  order_date: string;
  supplier_name: string;
  product_id: number;
  product_name: string;
  old_price: string;
  new_price: string;
  variance_percent: string;
}

interface VarianceData {
  date_from: string;
  date_to: string;
  count: number;
  rows: VarianceRow[];
}

/** نسبة مئوية محفوظة كنص عشري — تُقرأ بالمئات لتفادي عوامات العرض. */
function pctHundredths(value: string | number): number {
  return Math.round(Number(value) * 100);
}

function fmtPct(hundredths: number): string {
  // خانتان عشريتان: الاختبار يثبّت "+5.00%" و"-10.00%".
  return fmtPctShared(hundredths / 100);
}

function pctTone(hundredths: number): string {
  if (hundredths > 0) return "var(--danger, #dc2626)";
  if (hundredths < 0) return "var(--success, #16a34a)";
  return "inherit";
}

export function PurchasePriceVariancePage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const rep = useLoad<VarianceData>(
    () =>
      apiGet<VarianceData>(
        `/reports/purchase-price-variance/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;
  const rows = report?.rows ?? [];

  const perProduct = new Map<string, number[]>();
  for (const row of rows) {
    const list = perProduct.get(row.product_name) ?? [];
    list.push(pctHundredths(row.variance_percent));
    perProduct.set(row.product_name, list);
  }
  const productAverages = [...perProduct.entries()]
    .map(([name, list]) => ({
      name,
      average: Math.round(list.reduce((a, b) => a + b, 0) / list.length),
      count: list.length,
    }))
    .sort((a, b) => Math.abs(b.average) - Math.abs(a.average));
  const maxRise = rows.reduce(
    (max, row) => Math.max(max, pctHundredths(row.variance_percent)),
    Number.NEGATIVE_INFINITY,
  );
  const overallAverage = rows.length
    ? Math.round(
        rows.reduce((sum, row) => sum + pctHundredths(row.variance_percent), 0) / rows.length,
      )
    : 0;

  return (
    <div>
      <PageHeader
        title="انحراف أسعار الشراء"
        subtitle="سعر كل بند في أمر شراء مقابل آخر سعر شراء مسجَّل لنفس الصنف قبل تاريخ الأمر"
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
      <Card title="بنود أوامر الشراء ومقارنتها بسعر الشراء السابق">
        <ReportToolbar
          path="/reports/purchase-price-variance/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        <div className="notice-box">
          المرجع هو آخر فاتورة شراء مرحّلة لنفس الصنف في نفس الفرع قبل تاريخ الأمر.
          البنود التي لا سعر شراء سابق لها لا تظهر (لا شيء تقارن به)، والنسبة
          الموجبة ارتفاع في التكلفة مقابل الشراء السابق — ليست مقارنة بسعر السوق.
        </div>
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>عدد البنود المقارَنة</span>
                <strong>{report.count}</strong>
              </div>
              <div className="kpi">
                <span>أصناف مختلفة</span>
                <strong>{perProduct.size}</strong>
              </div>
              <div className="kpi">
                <span>متوسط الانحراف</span>
                <strong>{rows.length ? fmtPct(overallAverage) : "—"}</strong>
              </div>
              <div className="kpi">
                <span>أعلى ارتفاع</span>
                <strong>{rows.length ? fmtPct(maxRise) : "—"}</strong>
              </div>
            </div>
            {rows.length === 0 ? (
              <p className="muted">لا بنود قابلة للمقارنة في هذه الفترة.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>أمر الشراء</th>
                      <th>التاريخ</th>
                      <th>المورد</th>
                      <th>الصنف</th>
                      <th className="num">السعر السابق</th>
                      <th className="num">السعر الجديد</th>
                      <th className="num">الانحراف</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, index) => {
                      const hundredths = pctHundredths(row.variance_percent);
                      return (
                        <tr key={`${row.order_number}-${row.product_id}-${index}`}>
                          <td className="nowrap">{row.order_number}</td>
                          <td className="nowrap">{fmtDateDMY(row.order_date)}</td>
                          <td>{row.supplier_name}</td>
                          <td>{row.product_name}</td>
                          <td className="num">{fmtMoney(row.old_price)}</td>
                          <td className="num">{fmtMoney(row.new_price)}</td>
                          <td className="num" style={{ color: pctTone(hundredths), fontWeight: 600 }}>
                            {fmtPct(hundredths)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {productAverages.length > 0 && (
              <>
                <h4 className="sub-title">متوسط الانحراف لكل صنف</h4>
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الصنف</th>
                        <th className="num">عدد البنود</th>
                        <th className="num">متوسط الانحراف</th>
                      </tr>
                    </thead>
                    <tbody>
                      {productAverages.map((item) => (
                        <tr key={item.name}>
                          <td>{item.name}</td>
                          <td className="num">{item.count}</td>
                          <td
                            className="num"
                            style={{ color: pctTone(item.average), fontWeight: 600 }}
                          >
                            {fmtPct(item.average)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="purchase_price_variance"
          title="انحراف أسعار الشراء"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note="المرجع: آخر فاتورة شراء مرحّلة لنفس الصنف في نفس الفرع قبل تاريخ الأمر — وليست مقارنة بسعر السوق"
          sections={[
            {
              columns: [
                "أمر الشراء",
                "التاريخ",
                "المورد",
                "الصنف",
                "السعر السابق",
                "السعر الجديد",
                "الانحراف",
              ],
              rows: rows.map((row) => [
                row.order_number,
                fmtDateDMY(row.order_date),
                row.supplier_name,
                row.product_name,
                fmtMoney(row.old_price),
                fmtMoney(row.new_price),
                fmtPct(pctHundredths(row.variance_percent)),
              ]),
              totalRow: ["الإجمالي", "", "", `${report.count} بند`, "", "", rows.length ? fmtPct(overallAverage) : "—"],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
