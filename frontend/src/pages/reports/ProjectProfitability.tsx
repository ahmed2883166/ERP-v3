// ربحية كل المشاريع في تقرير واحد: كل صف هو تقرير تكلفة المشروع نفسه
// (نفس الإيراد والتكاليف والهامش وEAC) — لا حساب موازٍ.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { DataTable, Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, type BadgeTone } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateArLong } from "../../datesAr";


/**
 * الحقل اللي مش موجود في رد الـAPI ما يظهرش `NaN` على الشاشة: النسبة تبقى «—».
 * «—» تقول «مش موجود»؛ الصفر بيكذب لأنه بيقول «النسبة صفر».
 */
function pctOrDash(value: string | number | null | undefined): string {
  if (value == null || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return `${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
}

/** عدد صحيح أو «—» لو الحقل غاب — نفس قاعدة النسبة. */
function countOrDash(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString("en-US");
}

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
  // الفلاتر تُقرأ من الرابط أيضًا: زرار «تقرير التكلفة» في شاشة المشاريع
  // بيوصل هنا بـ?project=<id> (٢٧/١٢) — من غير قراءة الـparam الزرار كان
  // بيفتح الشاشة بلا فلتر، أي بلا فايدة.
  const urlParams = new URLSearchParams(window.location.search);
  const linkedProject = urlParams.get("project") ?? "";
  const linkedDateTo = urlParams.get("date_to") ?? "";
  const [dateTo, setDateTo] = useState(linkedDateTo);
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState(linkedDateTo);
  // فلتر «مشروع واحد»: الشاشة دي بقت المالك الوحيد لتقرير تكلفة/ربحية
  // المشروع (٢٧/١٢) بعد شيل شاشة «تقارير تكلفة المشاريع» — نفس الأرقام:
  // إيراد المستخلصات، التكاليف، الهامش، والتكلفة عند الإتمام (EAC).
  const [projectId, setProjectId] = useState(linkedProject);
  const [appliedProject, setAppliedProject] = useState(linkedProject);
  const projects = useLoad<{ id: number; name: string }[]>(
    () => apiGet<{ id: number; name: string }[]>(`/contracting/projects/?company=${companyId ?? 0}`),
    [companyId],
  );

  const dateQuery = applied ? `&date_to=${applied}` : "";
  const projectQuery = appliedProject ? `&project=${appliedProject}` : "";
  const rep = useLoad<ProjectProfitabilityData>(
    () =>
      apiGet<ProjectProfitabilityData>(
        `/reports/project-profitability/?company=${companyId}${dateQuery}${projectQuery}`,
      ),
    [companyId, applied, appliedProject],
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
        title="ربحية المشاريع"
        subtitle="كل المشاريع في تقرير واحد: الإيراد المعتمد مقابل التكاليف، الهامش، والتكلفة عند الإتمام"
      />
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>تاريخ القطع (اختياري)</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <label className="field">
            <span>المشروع</span>
            <select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
              <option value="">كل المشاريع</option>
              {(projects.data ?? []).map((project) => (
                <option key={project.id} value={String(project.id)}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button
              variant="primary"
              type="button"
              onClick={() => {
                setApplied(dateTo);
                setAppliedProject(projectId);
              }}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="ربحية المشاريع">
        <ReportToolbar
          path="/reports/project-profitability/"
          query={`company=${companyId}${dateQuery}${projectQuery}`}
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
                <strong>{pctOrDash(report.total_margin_pct)}</strong>
              </div>
              <div className="kpi">
                <span>مشاريع خاسرة</span>
                <strong>{countOrDash(report.loss_projects)}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد بيانات بعد.</p>
            ) : (
              <DataTable
                searchable={false}
                columns={[
                  {
                    key: "project_name",
                    header: "المشروع",
                    emphasis: "name",
                    render: (row) => row.project_name,
                    // «قيمة العقد» نزلت سطرًا ثانويًا تحت المشروع (سياق لا رقم
                    // مقارنة): العمودان كانا يخرجان الجدول 51px عن الحاوية عند
                    // 1024 ويقصّان رأس «المشروع».
                    secondary: (row) => row.client_name || undefined,
                  },
                  {
                    key: "status",
                    header: "الحالة",
                    width: "6.5rem",
                    render: (row) => (
                      <StatusBadge tone={statusTone(row.status)} dot>
                        {statusLabel(row.status)}
                      </StatusBadge>
                    ),
                  },
                  { key: "revenue", header: "الإيراد", numeric: true, render: (row) => fmtMoney(row.revenue) },
                  {
                    key: "total_cost",
                    header: "التكاليف",
                    numeric: true,
                    render: (row) => fmtMoney(row.total_cost),
                  },
                  {
                    key: "gross_profit",
                    header: "مجمل الربح",
                    numeric: true,
                    render: (row) => fmtMoney(row.gross_profit),
                  },
                  {
                    key: "margin_pct",
                    header: "الهامش %",
                    numeric: true,
                    render: (row) => pctOrDash(row.margin_pct),
                  },
                  {
                    key: "details",
                    header: "",
                    width: "3.5rem",
                    render: (row) => (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        aria-expanded={openRows.has(row.project_id)}
                        aria-label={openRows.has(row.project_id) ? "إخفاء التفاصيل" : "تفاصيل المشروع"}
                        onClick={() => toggleRow(row.project_id)}
                      >
                        {openRows.has(row.project_id) ? "▾" : "▸"}
                      </button>
                    ),
                  },
                ]}
                rows={report.rows}
                rowKey={(row) => row.project_id}
                renderDetailRow={(row) =>
                  openRows.has(row.project_id) ? (
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(14rem, 1fr))",
                        gap: "0.35rem 1.5rem",
                      }}
                    >
                      <span>
                        <span className="muted">قيمة العقد: </span>
                        <strong className="num">{fmtMoney(row.contract_value)}</strong>
                      </span>
                      <span>
                        <span className="muted">غير محصّل: </span>
                        <strong className="num">{fmtMoney(row.outstanding)}</strong>
                      </span>
                      <span>
                        <span className="muted">التكلفة عند الإتمام: </span>
                        <strong className="num">{fmtMoney(row.estimate_at_completion)}</strong>
                      </span>
                      <span>
                        <span className="muted">العميل: </span>
                        <strong>{row.client_name || "—"}</strong>
                      </span>
                    </div>
                  ) : null
                }
                footer={[
                  "الإجمالي",
                  null,
                  fmtMoney(report.totals.revenue),
                  fmtMoney(report.totals.total_cost),
                  fmtMoney(report.totals.gross_profit),
                  pctOrDash(report.total_margin_pct),
                  null,
                ]}
              />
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
                pctOrDash(row.margin_pct),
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
                pctOrDash(report.total_margin_pct),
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
