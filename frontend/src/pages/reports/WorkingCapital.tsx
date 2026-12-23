// رأس المال العامل كقائمة بنود: الأصول المتداولة ناقص الخصوم المتداولة،
// مع تاريخ مقارنة. المصدر الميزانية نفسها وتصنيفاتها — نفس رقم شاشة النسب.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import {
  Card,
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  useLoad,
  type DataTableColumn,
} from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { fmtDateArLong } from "../../datesAr";
import { today } from "../commercial";

interface WorkingCapitalRow {
  side: "asset" | "liability";
  side_ar: string;
  code: string;
  name: string;
  level: number;
  amount: string;
  prior_amount: string;
  change: string;
}

interface WorkingCapitalData {
  as_of: string;
  compare_as_of: string;
  current_assets: string;
  current_liabilities: string;
  working_capital: string;
  prior_current_assets: string;
  prior_current_liabilities: string;
  prior_working_capital: string;
  change: string;
  current_ratio: string | null;
  prior_current_ratio: string | null;
  current_assets_label_ar: string;
  current_liabilities_label_ar: string;
  rows: WorkingCapitalRow[];
  note_ar: string;
  read_only: boolean;
}

function fmtTimes(value: string | null): string {
  if (value == null) return "—";
  return `${Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}×`;
}

export function WorkingCapitalPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [compareAsOf, setCompareAsOf] = useState("");
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({ asOf: today(), compareAsOf: "" });

  const compareQuery = applied.compareAsOf ? `&compare_as_of=${applied.compareAsOf}` : "";
  const rep = useLoad<WorkingCapitalData>(
    () =>
      apiGet<WorkingCapitalData>(
        `/reports/working-capital/?company=${companyId}&as_of=${applied.asOf}${compareQuery}`,
      ),
    [companyId, applied.asOf, applied.compareAsOf],
  );
  const report = rep.data;
  // نفس الأعمدة الستة وبنفس الترتيب، عبر الجدول الموحّد DataTable.
  const columns: DataTableColumn<WorkingCapitalRow>[] = [
    { key: "side_ar", header: "القسم", width: "6.5rem", render: (row) => row.side_ar },
    {
      key: "code",
      header: "الكود",
      className: "nowrap",
      width: "6rem",
      render: (row) => row.code,
    },
    {
      key: "name",
      header: "الحساب",
      text: true,
      render: (row) => (
        <span style={{ paddingRight: `${0.6 * row.level}rem` }}>{row.name}</span>
      ),
    },
    { key: "amount", header: "المبلغ", numeric: true, render: (row) => fmtMoney(row.amount) },
    {
      key: "prior_amount",
      header: "تاريخ المقارنة",
      numeric: true,
      render: (row) => fmtMoney(row.prior_amount),
    },
    { key: "change", header: "التغير", numeric: true, render: (row) => fmtMoney(row.change) },
  ];

  return (
    <div>
      <PageHeader
        title="رأس المال العامل"
        subtitle="الأصول المتداولة ناقص الخصوم المتداولة، ببنودها ومقارنة بتاريخ سابق"
      />
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>تاريخ التقرير</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <label className="field">
            <span>تاريخ المقارنة (اختياري)</span>
            <DateInput value={compareAsOf} onChange={setCompareAsOf} />
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied({ asOf, compareAsOf })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="بنود رأس المال العامل">
        <ReportToolbar
          path="/reports/working-capital/"
          query={`company=${companyId}&as_of=${applied.asOf}${compareQuery}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {report && <div className="notice-box">{report.note_ar}</div>}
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
                <span>رأس المال العامل</span>
                <strong>{fmtMoney(report.working_capital)}</strong>
              </div>
              <div className="kpi">
                <span>{report.current_assets_label_ar}</span>
                <strong>{fmtMoney(report.current_assets)}</strong>
              </div>
              <div className="kpi">
                <span>{report.current_liabilities_label_ar}</span>
                <strong>{fmtMoney(report.current_liabilities)}</strong>
              </div>
              <div className="kpi">
                <span>نسبة التداول</span>
                <strong>{fmtTimes(report.current_ratio)}</strong>
              </div>
              <div className="kpi">
                <span>رأس المال العامل في {fmtDateDMY(report.compare_as_of)}</span>
                <strong>{fmtMoney(report.prior_working_capital)}</strong>
              </div>
              <div className="kpi">
                <span>التغير</span>
                <strong>{fmtMoney(report.change)}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد بيانات بعد.</p>
            ) : (
              <DataTable
                columns={columns}
                rows={report.rows}
                rowKey={(row) => `${row.side}-${row.code}`}
                searchable={false}
                footer={[
                  "الإجمالي",
                  null,
                  "رأس المال العامل",
                  fmtMoney(report.working_capital),
                  fmtMoney(report.prior_working_capital),
                  fmtMoney(report.change),
                ]}
              />
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="working_capital"
          title="رأس المال العامل"
          period={`${fmtDateArLong(report.as_of)} مقابل ${fmtDateArLong(report.compare_as_of)}`}
          note={report.note_ar}
          sections={[
            {
              columns: ["القسم", "الكود", "الحساب", "المبلغ", "تاريخ المقارنة", "التغير"],
              rows: report.rows.map((row) => [
                row.side_ar,
                row.code,
                row.name,
                fmtMoney(row.amount),
                fmtMoney(row.prior_amount),
                fmtMoney(row.change),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "رأس المال العامل",
                fmtMoney(report.working_capital),
                fmtMoney(report.prior_working_capital),
                fmtMoney(report.change),
              ],
              numericFrom: 3,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
