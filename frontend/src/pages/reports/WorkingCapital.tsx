// رأس المال العامل كقائمة بنود: الأصول المتداولة ناقص الخصوم المتداولة،
// مع تاريخ مقارنة. المصدر الميزانية نفسها وتصنيفاتها — نفس رقم شاشة النسب.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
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
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>القسم</th>
                      <th>الكود</th>
                      <th>الحساب</th>
                      <th className="num">المبلغ</th>
                      <th className="num">تاريخ المقارنة</th>
                      <th className="num">التغير</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rows.map((row) => (
                      <tr key={`${row.side}-${row.code}`}>
                        <td>{row.side_ar}</td>
                        <td className="nowrap">{row.code}</td>
                        <td style={{ paddingRight: `${0.6 * row.level}rem` }}>{row.name}</td>
                        <td className="num">{fmtMoney(row.amount)}</td>
                        <td className="num">{fmtMoney(row.prior_amount)}</td>
                        <td className="num">{fmtMoney(row.change)}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td>الإجمالي</td>
                      <td />
                      <td>رأس المال العامل</td>
                      <td className="num">{fmtMoney(report.working_capital)}</td>
                      <td className="num">{fmtMoney(report.prior_working_capital)}</td>
                      <td className="num">{fmtMoney(report.change)}</td>
                    </tr>
                  </tfoot>
                </table>
              </div>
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
