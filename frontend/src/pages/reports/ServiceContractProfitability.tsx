// ربحية العقود الخدمية: الإيراد المفوتر ناقص الخامات المصروفة وعمالة
// الفنيين الموزّعة من دورة الرواتب. ما لا يُنسب لعقد يظهر «غير موزّع».
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface ContractProfitRow {
  contract_id: number;
  title: string;
  customer: string;
  status: string;
  billing_mode: string;
  contract_value: string;
  orders: number;
  unbilled_orders: number;
  revenue: string;
  returns: string;
  materials_cost: string;
  labor_cost: string;
  total_cost: string;
  profit: string;
  margin_pct: string;
}

interface ContractProfitabilityData {
  date_from: string;
  date_to: string;
  count: number;
  rows: ContractProfitRow[];
  totals: {
    revenue: string;
    returns: string;
    materials_cost: string;
    labor_cost: string;
    total_cost: string;
    profit: string;
  };
  total_margin_pct: string;
  loss_contracts: number;
  unallocated: {
    materials_cost: string;
    labor_cost: string;
    total_cost: string;
    orders: number;
    note_ar: string;
  };
  basis_ar: string;
  read_only: boolean;
}

export function ServiceContractProfitabilityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });

  const rep = useLoad<ContractProfitabilityData>(
    () =>
      apiGet<ContractProfitabilityData>(
        `/reports/service-contract-profitability/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="ربحية العقود الخدمية"
        subtitle="الإيراد المفوتر لكل عقد مقابل خاماته وعمالة فنييه — وما لا يُنسب لعقد يظهر غير موزّع"
      />
      <Card title="الفلاتر">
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
      <Card title="ربحية العقود">
        <ReportToolbar
          path="/reports/service-contract-profitability/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {report?.basis_ar?.trim() ? <div className="notice-box">{report.basis_ar}</div> : null}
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
                <span>عدد العقود</span>
                <strong>{Number(report.count).toLocaleString("en-US")}</strong>
              </div>
              <div className="kpi">
                <span>الإيراد المفوتر</span>
                <strong>{fmtMoney(report.totals.revenue)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي التكلفة</span>
                <strong>{fmtMoney(report.totals.total_cost)}</strong>
              </div>
              <div className="kpi">
                <span>الربح</span>
                <strong>{fmtMoney(report.totals.profit)}</strong>
              </div>
              <div className="kpi">
                <span>هامش الربح</span>
                <strong>{Number(report.total_margin_pct).toLocaleString("en-US")}%</strong>
              </div>
              <div className="kpi">
                <span>عقود خاسرة</span>
                <strong>{Number(report.loss_contracts).toLocaleString("en-US")}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد عقود بعد.</p>
            ) : (
              <DataTable
                searchable={false}
                columns={[
                  {
                    key: "title",
                    header: "العقد",
                    emphasis: "name",
                    render: (row) => row.title,
                    secondary: (row) => row.customer || undefined,
                  },
                  { key: "orders", header: "أوامر", numeric: true, render: (row) => row.orders },
                  { key: "unbilled_orders", header: "غير مفوترة", numeric: true, render: (row) => row.unbilled_orders },
                  { key: "revenue", header: "الإيراد", numeric: true, render: (row) => fmtMoney(row.revenue) },
                  {
                    key: "materials_cost",
                    header: "خامات",
                    numeric: true,
                    render: (row) => fmtMoney(row.materials_cost),
                  },
                  { key: "labor_cost", header: "عمالة", numeric: true, render: (row) => fmtMoney(row.labor_cost) },
                  {
                    key: "total_cost",
                    header: "إجمالي التكلفة",
                    numeric: true,
                    render: (row) => fmtMoney(row.total_cost),
                  },
                  { key: "profit", header: "الربح", numeric: true, render: (row) => fmtMoney(row.profit) },
                  {
                    key: "margin_pct",
                    header: "الهامش %",
                    numeric: true,
                    render: (row) =>
                      `${Number(row.margin_pct).toLocaleString("en-US", {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })}%`,
                  },
                ]}
                rows={report.rows}
                rowKey={(row) => row.contract_id}
                footer={[
                  "الإجمالي",
                  null,
                  null,
                  fmtMoney(report.totals.revenue),
                  fmtMoney(report.totals.materials_cost),
                  fmtMoney(report.totals.labor_cost),
                  fmtMoney(report.totals.total_cost),
                  fmtMoney(report.totals.profit),
                  `${Number(report.total_margin_pct).toLocaleString("en-US")}%`,
                ]}
              />
            )}

            <div className="notice-box">
              {report.unallocated.note_ar} خامات: {fmtMoney(report.unallocated.materials_cost)} — عمالة:{" "}
              {fmtMoney(report.unallocated.labor_cost)} — الإجمالي: {fmtMoney(report.unallocated.total_cost)} — أوامر:{" "}
              {Number(report.unallocated.orders).toLocaleString("en-US")}.
            </div>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="service_contract_profitability"
          title="ربحية العقود الخدمية"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.basis_ar}
          sections={[
            {
              columns: ["العقد", "العميل", "أوامر", "الإيراد", "خامات", "عمالة", "إجمالي التكلفة", "الربح", "الهامش %"],
              rows: report.rows.map((row) => [
                row.title,
                row.customer || "—",
                String(row.orders),
                fmtMoney(row.revenue),
                fmtMoney(row.materials_cost),
                fmtMoney(row.labor_cost),
                fmtMoney(row.total_cost),
                fmtMoney(row.profit),
                Number(row.margin_pct).toLocaleString("en-US", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                }),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                fmtMoney(report.totals.revenue),
                fmtMoney(report.totals.materials_cost),
                fmtMoney(report.totals.labor_cost),
                fmtMoney(report.totals.total_cost),
                fmtMoney(report.totals.profit),
                Number(report.total_margin_pct).toLocaleString("en-US"),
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
