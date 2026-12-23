// دوران المخزون لكل صنف: تكلفة البضاعة المباعة ÷ متوسط قيمة المخزون.
// إجمالي الشركة هو نفسه رقم شاشة النسب (نفس مكوّناتها)، والفرق بين
// مجموع الأصناف والإجمالي يُعلن في بطاقة المطابقة لا يُخفى.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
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
  // سطر تفاصيل تحت الصف للأعمدة الزايدة (بلا تمرير أفقي).
  const [openRows, setOpenRows] = useState<Set<number>>(new Set());
  const toggleRow = (id: number) =>
    setOpenRows((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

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
              <DataTable
                searchable={false}
                columns={[
                  {
                    key: "product_name",
                    header: "الصنف",
                    emphasis: "name",
                    render: (row) => row.product_name,
                    secondary: (row) => row.sku || undefined,
                  },
                  {
                    key: "quantity_sold",
                    header: "الكمية المباعة",
                    numeric: true,
                    render: (row) => Number(row.quantity_sold).toLocaleString("en-US"),
                  },
                  {
                    key: "cogs",
                    header: "تكلفة المبيعات",
                    numeric: true,
                    render: (row) => fmtMoney(row.cogs),
                  },
                  {
                    key: "average_value",
                    header: "متوسط المخزون",
                    numeric: true,
                    render: (row) => fmtMoney(row.average_value),
                  },
                  {
                    key: "turnover",
                    header: "معدل الدوران",
                    numeric: true,
                    render: (row) => fmtTimes(row.turnover),
                  },
                  {
                    key: "days_on_hand",
                    header: "أيام المخزون",
                    numeric: true,
                    render: (row) => fmtDays(row.days_on_hand),
                  },
                  {
                    key: "reason_ar",
                    header: "ملاحظة",
                    text: true,
                    render: (row) => row.reason_ar || "—",
                  },
                  {
                    key: "details",
                    header: "",
                    width: "3.5rem",
                    render: (row) => (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        aria-expanded={openRows.has(row.product_id)}
                        aria-label={openRows.has(row.product_id) ? "إخفاء التفاصيل" : "تفاصيل المخزون"}
                        onClick={() => toggleRow(row.product_id)}
                      >
                        {openRows.has(row.product_id) ? "▾" : "▸"}
                      </button>
                    ),
                  },
                ]}
                rows={report.rows}
                rowKey={(row) => row.product_id}
                renderDetailRow={(row) =>
                  openRows.has(row.product_id) ? (
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(14rem, 1fr))",
                        gap: "0.35rem 1.5rem",
                      }}
                    >
                      <span>
                        <span className="muted">مخزون أول الفترة: </span>
                        <strong className="num">{fmtMoney(row.opening_value)}</strong>
                      </span>
                      <span>
                        <span className="muted">مخزون آخر الفترة: </span>
                        <strong className="num">{fmtMoney(row.closing_value)}</strong>
                      </span>
                    </div>
                  ) : null
                }
                footer={[
                  "الإجمالي",
                  null,
                  fmtMoney(report.item_totals.cogs),
                  fmtMoney(report.item_totals.average_inventory),
                  fmtTimes(report.item_totals.turnover),
                  fmtDays(report.item_totals.days_on_hand),
                  null,
                  null,
                ]}
              />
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
