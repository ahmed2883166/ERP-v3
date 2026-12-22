// ربحية كل المشاريع في تقرير واحد: كل صف هو تقرير تكلفة المشروع نفسه
// (نفس الإيراد والتكاليف والهامش وEAC) — لا حساب موازٍ.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, type BadgeTone } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateArLong } from "../../datesAr";

interface ProjectProfitRow {
  project_id: number;
  project_name: string;
  client_name: string;
  status: string;
  budget: string;
  contract_value: string;
  revenue: string;
  total_cost: string;
  gross_profit: string;
  profit_after_adjustments: string;
  margin_pct: string;
  billed_pct: string;
  outstanding: string;
  estimate_at_completion: string;
  forecast_variance: string;
  over_budget: boolean;
}

interface ProjectProfitabilityData {
  date_to: string | null;
  count: number;
  rows: ProjectProfitRow[];
  totals: {
    contract_value: string;
    revenue: string;
    total_cost: string;
    gross_profit: string;
    outstanding: string;
    estimate_at_completion: string;
  };
  total_margin_pct: string;
  loss_projects: number;
  over_budget_projects: number;
  basis_ar: string;
  read_only: boolean;
}

function statusTone(status: string): BadgeTone {
  switch (status) {
    case "ACTIVE":
      return "green";
    case "COMPLETED":
      return "blue";
    case "ON_HOLD":
      return "amber";
    case "CANCELLED":
      return "red";
    default:
      return "grey";
  }
}

function statusLabel(status: string): string {
  switch (status) {
    case "PLANNING":
      return "تخطيط";
    case "ACTIVE":
      return "جاري";
    case "ON_HOLD":
      return "متوقف مؤقتًا";
    case "COMPLETED":
      return "مكتمل";
    case "CANCELLED":
      return "ملغى";
    default:
      return status;
  }
}

export function ProjectProfitabilityPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateTo, setDateTo] = useState("");
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState("");

  const dateQuery = applied ? `&date_to=${applied}` : "";
  const rep = useLoad<ProjectProfitabilityData>(
    () => apiGet<ProjectProfitabilityData>(`/reports/project-profitability/?company=${companyId}${dateQuery}`),
    [companyId, applied],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="ربحية المشاريع"
        subtitle="كل المشاريع في تقرير واحد: الإيراد المعتمد مقابل التكاليف، الهامش، والتكلفة عند الإتمام"
      />
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>تاريخ القطع (اختياري)</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied(dateTo)}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="ربحية المشاريع">
        <ReportToolbar
          path="/reports/project-profitability/"
          query={`company=${companyId}${dateQuery}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {report && <div className="notice-box">{report.basis_ar}</div>}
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
                <span>عدد المشاريع</span>
                <strong>{Number(report.count).toLocaleString("en-US")}</strong>
              </div>
              <div className="kpi">
                <span>الإيراد المعتمد</span>
                <strong>{fmtMoney(report.totals.revenue)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي التكاليف</span>
                <strong>{fmtMoney(report.totals.total_cost)}</strong>
              </div>
              <div className="kpi">
                <span>مجمل الربح</span>
                <strong>{fmtMoney(report.totals.gross_profit)}</strong>
              </div>
              <div className="kpi">
                <span>هامش الربح</span>
                <strong>{Number(report.total_margin_pct).toLocaleString("en-US")}%</strong>
              </div>
              <div className="kpi">
                <span>مشاريع خاسرة</span>
                <strong>{Number(report.loss_projects).toLocaleString("en-US")}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد بيانات بعد.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>المشروع</th>
                      <th>العميل</th>
                      <th>الحالة</th>
                      <th className="num">قيمة العقد</th>
                      <th className="num">الإيراد</th>
                      <th className="num">التكاليف</th>
                      <th className="num">مجمل الربح</th>
                      <th className="num">الهامش %</th>
                      <th className="num">غير محصّل</th>
                      <th className="num">التكلفة عند الإتمام</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rows.map((row) => (
                      <tr key={row.project_id}>
                        <td>{row.project_name}</td>
                        <td>{row.client_name || "—"}</td>
                        <td>
                          <StatusBadge tone={statusTone(row.status)} dot>
                            {statusLabel(row.status)}
                          </StatusBadge>
                        </td>
                        <td className="num">{fmtMoney(row.contract_value)}</td>
                        <td className="num">{fmtMoney(row.revenue)}</td>
                        <td className="num">{fmtMoney(row.total_cost)}</td>
                        <td className="num">{fmtMoney(row.gross_profit)}</td>
                        <td className="num">
                          {Number(row.margin_pct).toLocaleString("en-US", {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2,
                          })}
                          %
                        </td>
                        <td className="num">{fmtMoney(row.outstanding)}</td>
                        <td className="num">{fmtMoney(row.estimate_at_completion)}</td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td>الإجمالي</td>
                      <td />
                      <td />
                      <td className="num">{fmtMoney(report.totals.contract_value)}</td>
                      <td className="num">{fmtMoney(report.totals.revenue)}</td>
                      <td className="num">{fmtMoney(report.totals.total_cost)}</td>
                      <td className="num">{fmtMoney(report.totals.gross_profit)}</td>
                      <td className="num">{Number(report.total_margin_pct).toLocaleString("en-US")}%</td>
                      <td className="num">{fmtMoney(report.totals.outstanding)}</td>
                      <td className="num">{fmtMoney(report.totals.estimate_at_completion)}</td>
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
          docType="project_profitability"
          title="ربحية المشاريع"
          period={report.date_to ? `حتى ${fmtDateArLong(report.date_to)}` : undefined}
          note={report.basis_ar}
          sections={[
            {
              columns: [
                "المشروع",
                "العميل",
                "الحالة",
                "قيمة العقد",
                "الإيراد",
                "التكاليف",
                "مجمل الربح",
                "الهامش %",
                "غير محصّل",
                "التكلفة عند الإتمام",
              ],
              rows: report.rows.map((row) => [
                row.project_name,
                row.client_name || "—",
                statusLabel(row.status),
                fmtMoney(row.contract_value),
                fmtMoney(row.revenue),
                fmtMoney(row.total_cost),
                fmtMoney(row.gross_profit),
                Number(row.margin_pct).toLocaleString("en-US", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                }),
                fmtMoney(row.outstanding),
                fmtMoney(row.estimate_at_completion),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                fmtMoney(report.totals.contract_value),
                fmtMoney(report.totals.revenue),
                fmtMoney(report.totals.total_cost),
                fmtMoney(report.totals.gross_profit),
                Number(report.total_margin_pct).toLocaleString("en-US"),
                fmtMoney(report.totals.outstanding),
                fmtMoney(report.totals.estimate_at_completion),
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
