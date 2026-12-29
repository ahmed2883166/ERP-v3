// إهلاك الفترة ومطابقة 1400/1410 مع سجل الأصول: صف لكل أصل، ثم مطابقة
// السجل مع الحسابين. الفرق يُعرض ولا يُسوّى — قرار معتمد.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, type DataTableColumn } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface DepreciationRow {
  asset_id: number;
  code: string;
  name: string;
  category: string;
  acquisition_date: string;
  depreciation_start_date: string;
  cost: string;
  opening_accumulated: string;
  period_charge: string;
  closing_accumulated: string;
  net_book_value: string;
}

interface ReconciliationItem {
  account_code: string;
  label: string;
  register_total: string;
  ledger_balance: string;
  difference: string;
  basis: string;
  note: string;
  reconciled: boolean;
}

interface DepreciationData {
  date_from: string;
  date_to: string;
  rows: DepreciationRow[];
  totals: {
    cost: string;
    opening_accumulated: string;
    period_charge: string;
    closing_accumulated: string;
    net_book_value: string;
  };
  reconciliation: ReconciliationItem[];
  reconciled: boolean;
  difference_total: string;
}

export function PeriodDepreciationPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const query = `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`;
  const rep = useLoad<DepreciationData>(
    () => apiGet<DepreciationData>(`/reports/period-depreciation/?${query}`),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;

  const columns: DataTableColumn<DepreciationRow>[] = [
    {
      key: "name",
      header: "الأصل",
      text: true,
      render: (row) => (
        <>
          {row.name}
          <span className="cell-sub">
            {row.code}
            {row.category ? ` — ${row.category}` : ""}
          </span>
        </>
      ),
    },
    { key: "acquisition_date", header: "الاقتناء", className: "nowrap", width: "7rem", render: (row) => fmtDateDMY(row.acquisition_date) },
    { key: "cost", header: "التكلفة", numeric: true, render: (row) => fmtMoney(row.cost) },
    { key: "opening_accumulated", header: "مجمع افتتاحي", numeric: true, render: (row) => fmtMoney(row.opening_accumulated) },
    { key: "period_charge", header: "إهلاك الفترة", numeric: true, render: (row) => fmtMoney(row.period_charge) },
    { key: "closing_accumulated", header: "مجمع ختامي", numeric: true, render: (row) => fmtMoney(row.closing_accumulated) },
    { key: "net_book_value", header: "صافي القيمة", numeric: true, render: (row) => fmtMoney(row.net_book_value) },
  ];

  const reconColumns: DataTableColumn<ReconciliationItem>[] = [
    {
      key: "label",
      header: "الحساب",
      text: true,
      render: (row) => (
        <>
          {row.label}
          <span className="cell-sub">{row.account_code}</span>
        </>
      ),
    },
    { key: "register_total", header: "رصيد السجل", numeric: true, render: (row) => fmtMoney(row.register_total) },
    { key: "ledger_balance", header: "رصيد الدفتر", numeric: true, render: (row) => fmtMoney(row.ledger_balance) },
    { key: "difference", header: "الفرق", numeric: true, render: (row) => fmtMoney(row.difference) },
    { key: "basis", header: "الأساس", render: (row) => row.basis },
  ];

  return (
    <div>
      <PageHeader
        title="إهلاك الفترة ومطابقة 1400/1410"
        subtitle="إهلاك كل أصل في الفترة، ومطابقة سجل الأصول مع تكلفة 1400 ومجمع 1410 في الدفتر"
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
      <Card title="الأصول والإهلاك">
        <ReportToolbar path="/reports/period-depreciation/" query={query} disabled={!report} onPrint={() => setShowPrint(true)} />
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
                <span>تكلفة الأصول</span>
                <strong>{fmtMoney(report.totals.cost)}</strong>
              </div>
              <div className="kpi">
                <span>إهلاك الفترة</span>
                <strong>{fmtMoney(report.totals.period_charge)}</strong>
              </div>
              <div className="kpi">
                <span>المجمع الختامي</span>
                <strong>{fmtMoney(report.totals.closing_accumulated)}</strong>
              </div>
              <div className="kpi">
                <span>صافي القيمة الدفترية</span>
                <strong>{fmtMoney(report.totals.net_book_value)}</strong>
              </div>
            </div>
            {report.rows.length === 0 ? (
              <EmptyState title="لا توجد أصول مسجّلة." />
            ) : (
              <DataTable
                columns={columns}
                rows={report.rows}
                rowKey={(row) => row.asset_id}
                searchable={false}
                footer={[
                  "الإجمالي",
                  "",
                  fmtMoney(report.totals.cost),
                  fmtMoney(report.totals.opening_accumulated),
                  fmtMoney(report.totals.period_charge),
                  fmtMoney(report.totals.closing_accumulated),
                  fmtMoney(report.totals.net_book_value),
                ]}
              />
            )}
            <div className="notice-box">
              {report.reconciled
                ? "سجل الأصول مطابق للحسابين 1400 و1410 — لا فرق."
                : `فرق إجمالي ${fmtMoney(report.difference_total)} — يُعرض ولا يُسوّى (أصل في الدفتر بلا سجل أو إهلاك مرحّل يدويًا).`}
            </div>
            <DataTable
              columns={reconColumns}
              rows={report.reconciliation}
              rowKey={(row) => row.account_code}
              searchable={false}
              dense
              caption="مطابقة سجل الأصول مع الحسابين 1400 و1410"
            />
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="period_depreciation"
          title="إهلاك الفترة ومطابقة 1400/1410"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note="الفرق في المطابقة يُعرض ولا يُسوّى."
          sections={[
            {
              columns: ["الأصل", "الكود", "الاقتناء", "التكلفة", "مجمع افتتاحي", "إهلاك الفترة", "مجمع ختامي", "صافي القيمة"],
              rows: report.rows.map((row) => [
                row.name,
                row.code,
                fmtDateDMY(row.acquisition_date),
                fmtMoney(row.cost),
                fmtMoney(row.opening_accumulated),
                fmtMoney(row.period_charge),
                fmtMoney(row.closing_accumulated),
                fmtMoney(row.net_book_value),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                fmtMoney(report.totals.cost),
                fmtMoney(report.totals.opening_accumulated),
                fmtMoney(report.totals.period_charge),
                fmtMoney(report.totals.closing_accumulated),
                fmtMoney(report.totals.net_book_value),
              ],
              numericFrom: 3,
            },
            {
              title: "مطابقة 1400/1410",
              columns: ["الحساب", "رصيد السجل", "رصيد الدفتر", "الفرق", "الأساس"],
              rows: report.reconciliation.map((item) => [
                `${item.label} (${item.account_code})`,
                fmtMoney(item.register_total),
                fmtMoney(item.ledger_balance),
                fmtMoney(item.difference),
                item.basis,
              ]),
              numericFrom: 1,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
