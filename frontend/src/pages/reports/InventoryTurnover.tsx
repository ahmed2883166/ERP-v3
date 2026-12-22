// دوران المخزون لكل صنف: تكلفة البضاعة المباعة ÷ متوسط قيمة المخزون.
// إجمالي الشركة هو نفسه رقم شاشة النسب (نفس مكوّناتها)، والفرق بين
// مجموع الأصناف والإجمالي يُعلن في بطاقة المطابقة لا يُخفى.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface TurnoverRow {
  product_id: number;
  product_name: string;
  sku: string;
  quantity_sold: string;
  cogs: string;
  opening_value: string;
  closing_value: string;
  average_value: string;
  turnover: string | null;
  days_on_hand: string | null;
  reason_ar: string | null;
}

interface TurnoverTotals {
  cogs: string;
  average_inventory: string;
  turnover: string | null;
  days_on_hand: string | null;
}

interface TurnoverData {
  date_from: string;
  date_to: string;
  period_days: number;
  count: number;
  rows: TurnoverRow[];
  item_totals: TurnoverTotals;
  company_totals: TurnoverTotals;
  reconciliation: {
    cogs_difference: string;
    average_inventory_difference: string;
    note_ar: string;
  };
  read_only: boolean;
}

function fmtTimes(value: string | null): string {
  if (value == null) return "—";
  return `${Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}×`;
}

function fmtDays(value: string | null): string {
  if (value == null) return "—";
  return `${Number(value).toLocaleString("en-US", { maximumFractionDigits: 1 })} يوم`;
}

export function InventoryTurnoverPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const rep = useLoad<TurnoverData>(
    () =>
      apiGet<TurnoverData>(
        `/reports/inventory-turnover/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="دوران المخزون"
        subtitle="تكلفة البضاعة المباعة ÷ متوسط قيمة المخزون — لكل صنف، وإجمالي الشركة من شاشة النسب"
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
      <Card title="دوران المخزون">
        <ReportToolbar
          path="/reports/inventory-turnover/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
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
                <span>معدل دوران المخزون (الشركة)</span>
                <strong>{fmtTimes(report.company_totals.turnover)}</strong>
              </div>
              <div className="kpi">
                <span>أيام المخزون (الشركة)</span>
                <strong>{fmtDays(report.company_totals.days_on_hand)}</strong>
              </div>
              <div className="kpi">
                <span>تكلفة البضاعة المباعة</span>
                <strong>{fmtMoney(report.company_totals.cogs)}</strong>
              </div>
              <div className="kpi">
                <span>متوسط المخزون</span>
                <strong>{fmtMoney(report.company_totals.average_inventory)}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد بيانات بعد.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الصنف</th>
                      <th>الكود</th>
                      <th className="num">الكمية المباعة</th>
                      <th className="num">تكلفة المبيعات</th>
                      <th className="num">مخزون أول الفترة</th>
                      <th className="num">مخزون آخر الفترة</th>
                      <th className="num">متوسط المخزون</th>
                      <th className="num">معدل الدوران</th>
                      <th className="num">أيام المخزون</th>
                      <th>ملاحظة</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rows.map((row) => (
                      <tr key={row.product_id}>
                        <td>{row.product_name}</td>
                        <td className="nowrap">{row.sku || "—"}</td>
                        <td className="num">{Number(row.quantity_sold).toLocaleString("en-US")}</td>
                        <td className="num">{fmtMoney(row.cogs)}</td>
                        <td className="num">{fmtMoney(row.opening_value)}</td>
                        <td className="num">{fmtMoney(row.closing_value)}</td>
                        <td className="num">{fmtMoney(row.average_value)}</td>
                        <td className="num">{fmtTimes(row.turnover)}</td>
                        <td className="num">{fmtDays(row.days_on_hand)}</td>
                        <td>{row.reason_ar || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td>الإجمالي</td>
                      <td />
                      <td />
                      <td className="num">{fmtMoney(report.item_totals.cogs)}</td>
                      <td />
                      <td />
                      <td className="num">{fmtMoney(report.item_totals.average_inventory)}</td>
                      <td className="num">{fmtTimes(report.item_totals.turnover)}</td>
                      <td className="num">{fmtDays(report.item_totals.days_on_hand)}</td>
                      <td />
                    </tr>
                  </tfoot>
                </table>
              </div>
            )}

            <div className="notice-box">
              {report.reconciliation.note_ar} فرق التكلفة:{" "}
              {fmtMoney(report.reconciliation.cogs_difference)} — فرق متوسط المخزون:{" "}
              {fmtMoney(report.reconciliation.average_inventory_difference)}.
            </div>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="inventory_turnover"
          title="دوران المخزون"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.reconciliation.note_ar}
          sections={[
            {
              title: "دوران المخزون لكل صنف",
              columns: [
                "الصنف",
                "الكود",
                "الكمية المباعة",
                "تكلفة المبيعات",
                "مخزون أول الفترة",
                "مخزون آخر الفترة",
                "متوسط المخزون",
                "معدل الدوران",
                "أيام المخزون",
              ],
              rows: report.rows.map((row) => [
                row.product_name,
                row.sku || "—",
                Number(row.quantity_sold).toLocaleString("en-US"),
                fmtMoney(row.cogs),
                fmtMoney(row.opening_value),
                fmtMoney(row.closing_value),
                fmtMoney(row.average_value),
                fmtTimes(row.turnover),
                fmtDays(row.days_on_hand),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                fmtMoney(report.item_totals.cogs),
                "",
                "",
                fmtMoney(report.item_totals.average_inventory),
                fmtTimes(report.item_totals.turnover),
                fmtDays(report.item_totals.days_on_hand),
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
