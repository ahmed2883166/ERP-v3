// ربحية النشاط الموحدة: إيراد وتكلفة مباشرة لكل نشاط، ثم «غير مُوزَّع»
// ومطابقة مع صافي قائمة الدخل — مجموع الأنشطة + غير المُوزَّع = صافي القائمة
// بالقرش. أي فرق يُعرض ولا يُسوّى. كل رقم من الخادم.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, type DataTableColumn } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface ActivityRow {
  activity: string;
  label: string;
  revenue: string;
  direct_cost: string;
  gross_profit: string;
  margin_pct: string | null;
}

interface SourceRow {
  source_type: string;
  amount: string;
}

interface ActivityData {
  date_from: string;
  date_to: string;
  rows: ActivityRow[];
  totals: { revenue: string; direct_cost: string; gross_profit: string };
  unallocated: { revenue: string; direct_cost: string; net: string; sources: SourceRow[] };
  income_statement_net: string;
  reconciliation: {
    activities_net: string;
    unallocated_net: string;
    income_statement_net: string;
    difference: string;
    reconciled: boolean;
    note: string;
  };
}

interface ReconLine {
  label: string;
  amount: string;
}

function fmtPct(value: string | null): string {
  if (value == null) return "—";
  return `${Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
}

export function ActivityProfitabilityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const query = `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`;
  const rep = useLoad<ActivityData>(
    () => apiGet<ActivityData>(`/reports/activity-profitability/?${query}`),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;

  const columns: DataTableColumn<ActivityRow>[] = [
    { key: "label", header: "النشاط", text: true, render: (row) => row.label },
    { key: "revenue", header: "الإيراد", numeric: true, render: (row) => fmtMoney(row.revenue) },
    { key: "direct_cost", header: "التكلفة المباشرة", numeric: true, render: (row) => fmtMoney(row.direct_cost) },
    { key: "gross_profit", header: "إجمالي الربح", numeric: true, render: (row) => fmtMoney(row.gross_profit) },
    { key: "margin_pct", header: "الهامش", numeric: true, render: (row) => fmtPct(row.margin_pct) },
  ];

  const sourceColumns: DataTableColumn<SourceRow>[] = [
    { key: "source_type", header: "نوع المصدر", text: true, render: (row) => row.source_type },
    { key: "amount", header: "المبلغ", numeric: true, render: (row) => fmtMoney(row.amount) },
  ];

  const reconLines: ReconLine[] = report
    ? [
        { label: "مجموع الأنشطة", amount: fmtMoney(report.reconciliation.activities_net) },
        { label: "غير مُوزَّع", amount: fmtMoney(report.reconciliation.unallocated_net) },
        { label: "صافي قائمة الدخل", amount: fmtMoney(report.reconciliation.income_statement_net) },
        { label: "الفرق", amount: fmtMoney(report.reconciliation.difference) },
      ]
    : [];
  const reconColumns: DataTableColumn<ReconLine>[] = [
    { key: "label", header: "البيان", text: true, render: (row) => row.label },
    { key: "amount", header: "المبلغ", numeric: true, width: "10rem", render: (row) => row.amount },
  ];

  return (
    <div>
      <PageHeader
        title="ربحية النشاط الموحدة"
        subtitle="إيراد وتكلفة مباشرة لكل نشاط، ثم غير المُوزَّع ومطابقة مع صافي قائمة الدخل"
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
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الأنشطة">
        <ReportToolbar path="/reports/activity-profitability/" query={query} disabled={!report} onPrint={() => setShowPrint(true)} />
        <div className="notice-box">
          تقرير دفترى — الأرقام من الدفتر مباشرة (نفس قائمة الدخل)، مش تكلفة صنف.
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
                <span>إيراد الأنشطة</span>
                <strong>{fmtMoney(report.totals.revenue)}</strong>
              </div>
              <div className="kpi">
                <span>التكلفة المباشرة</span>
                <strong>{fmtMoney(report.totals.direct_cost)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي الربح</span>
                <strong>{fmtMoney(report.totals.gross_profit)}</strong>
              </div>
              <div className="kpi">
                <span>غير مُوزَّع (صافي)</span>
                <strong>{fmtMoney(report.unallocated.net)}</strong>
              </div>
            </div>
            {report.rows.length === 0 ? (
              <EmptyState title="لا توجد حركة على الأنشطة في الفترة." />
            ) : (
              <DataTable
                columns={columns}
                rows={report.rows}
                rowKey={(row) => row.activity}
                searchable={false}
                footer={[
                  "الإجمالي",
                  fmtMoney(report.totals.revenue),
                  fmtMoney(report.totals.direct_cost),
                  fmtMoney(report.totals.gross_profit),
                  "",
                ]}
              />
            )}
            <DataTable
              columns={reconColumns}
              rows={reconLines}
              rowKey={(row) => row.label}
              searchable={false}
              dense
              caption="المطابقة مع قائمة الدخل"
            />
            <div className="notice-box">
              {report.reconciliation.reconciled
                ? "مجموع الأنشطة + غير المُوزَّع = صافي قائمة الدخل — مطابق."
                : `فرق ${fmtMoney(report.reconciliation.difference)} — بند في القائمة بلا نوع مصدر معروف، يُراجع لا يُسوّى.`}
            </div>
            {report.unallocated.sources.length > 0 && (
              <DataTable
                columns={sourceColumns}
                rows={report.unallocated.sources}
                rowKey={(row) => row.source_type}
                searchable={false}
                dense
                caption="مصادر غير المُوزَّع"
              />
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="activity_profitability"
          title="ربحية النشاط الموحدة"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.reconciliation.note}
          sections={[
            {
              columns: ["النشاط", "الإيراد", "التكلفة المباشرة", "إجمالي الربح", "الهامش"],
              rows: report.rows.map((row) => [
                row.label,
                fmtMoney(row.revenue),
                fmtMoney(row.direct_cost),
                fmtMoney(row.gross_profit),
                fmtPct(row.margin_pct),
              ]),
              totalRow: [
                "الإجمالي",
                fmtMoney(report.totals.revenue),
                fmtMoney(report.totals.direct_cost),
                fmtMoney(report.totals.gross_profit),
                "",
              ],
              numericFrom: 1,
            },
            {
              title: "غير مُوزَّع",
              columns: ["البيان", "المبلغ"],
              rows: [
                ["إيراد غير مُوزَّع", fmtMoney(report.unallocated.revenue)],
                ["تكلفة غير مُوزَّعة", fmtMoney(report.unallocated.direct_cost)],
                ["صافي غير المُوزَّع", fmtMoney(report.unallocated.net)],
                ...report.unallocated.sources.map((source) => [`مصدر: ${source.source_type}`, fmtMoney(source.amount)]),
              ],
              numericFrom: 1,
            },
            {
              title: "المطابقة مع قائمة الدخل",
              columns: ["البيان", "المبلغ"],
              rows: reconLines.map((line) => [line.label, line.amount]),
              numericFrom: 1,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
