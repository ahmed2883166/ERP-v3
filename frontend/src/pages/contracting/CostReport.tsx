import { useRef, useState } from "react";
import {
  contractingApi,
  fmtMoney,
  type ProjectCostReport,
} from "../../api";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { useContractingLookups } from "./shared";
import { TablePrintPreview } from "../../components/TablePrint";

function moneyRow(label: string, value: number | string | undefined, strong = false) {
  return (
    <tr>
      <th>{label}</th>
      <td className="num">{strong ? <strong>{fmtMoney(value)}</strong> : fmtMoney(value)}</td>
    </tr>
  );
}

export default function CostReportPage() {
  const { projects } = useContractingLookups();
  const [projectId, setProjectId] = useState("");

  const report = useLoad<ProjectCostReport | null>(
    () =>
      projectId
        ? contractingApi.projects.costReport(Number(projectId))
        : Promise.resolve(null),
    [projectId],
  );

  const r = report.data;
  const marginPct = r ? Number(r.margin_pct ?? 0) : 0;
  const billedPct = r ? Number(r.billed_pct ?? 0) : 0;
  const adjMarginPct = r ? Number(r.adjusted_margin_pct ?? 0) : 0;
  // سطر الإضافات والخصومات يظهر فقط إن كان على مستخلصات المشروع بنود فعلية،
  // فيبقى شكل التقرير العادي كما هو بلا بنود.
  const hasAdjustments = r
    ? Number(r.adjustments_additions ?? 0) !== 0 || Number(r.adjustments_deductions ?? 0) !== 0
    : false;
  // كارت الربح يعرض رقم القيد: الصافي بعد الإضافات والخصومات عند وجودها،
  // وإلا الإجمالي — حتى لا يظهر رقمان مختلفان لنفس الشيء في الشاشة الواحدة.
  const profitValue = hasAdjustments ? r?.profit_after_adjustments : r?.gross_profit;
  const profitMarginPct = hasAdjustments ? adjMarginPct : marginPct;

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  return (
    <div>
      <PageHeader title="تقارير تكلفة المشاريع" subtitle="إيراد المستخلصات المعتمدة مقابل تكاليف المشروع — الربح الإجمالي والميزانية" />

      <div className="no-print" style={{ marginBottom: "0.75rem" }}>
        <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
          طباعة / PDF
        </button>
      </div>
      <div ref={printRef}>
      <Card title="اختر المشروع">
        <form className="form-grid" onSubmit={(e) => e.preventDefault()}>
          <label className="field">
            <span>المشروع *</span>
            <select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
              <option value="">— اختر المشروع —</option>
              {(projects.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>{p.name}</option>
              ))}
            </select>
          </label>
        </form>
      </Card>

      {!projectId ? (
        <p className="muted">اختر مشروعًا أولًا لعرض تقرير تكلفته.</p>
      ) : report.loading ? (
        <Loading />
      ) : report.error ? (
        <ErrorBox message={report.error} />
      ) : !r ? (
        <p className="muted">لا يوجد تقرير لهذا المشروع.</p>
      ) : (
        <>
          <div className="row g-3 mb-3">
            <div className="col-md-3">
              <Card title="الإيراد (مستخلصات معتمدة)">
                <p className="h4 mb-0">{fmtMoney(r.revenue)}</p>
                <p className="muted small mb-0">
                  {billedPct.toFixed(1)}% من قيمة العقود السارية ({fmtMoney(r.contract_value)})
                </p>
              </Card>
            </div>
            <div className="col-md-3">
              <Card title="إجمالي التكلفة">
                <p className="h4 mb-0">{fmtMoney(r.total_cost)}</p>
                <p className="muted small mb-0">
                  الميزانية {fmtMoney(r.budget)} — الفرق {fmtMoney(r.budget_variance)}
                </p>
              </Card>
            </div>
            <div className="col-md-3">
              <Card title={hasAdjustments ? "الربح بعد الإضافات والخصومات" : "الربح الإجمالي"}>
                <p className={`h4 mb-0 ${Number(profitValue ?? 0) < 0 ? "text-danger" : "text-success"}`}>
                  {fmtMoney(profitValue)}
                </p>
                <p className="muted small mb-0">هامش الربح {profitMarginPct.toFixed(1)}%</p>
              </Card>
            </div>
            <div className="col-md-3">
              <Card title="المستحق على العملاء">
                <p className="h4 mb-0">{fmtMoney(r.outstanding)}</p>
                <p className="muted small mb-0">
                  محصَّل {fmtMoney(r.collected)} من {fmtMoney(r.collectible)}
                </p>
              </Card>
            </div>
          </div>

          <Card title={`تقرير التكلفة — ${r.project_name}`}>
            <div className="table-wrap">
              <table className="table">
                <tbody>
                  {moneyRow("قيمة العقود السارية", r.contract_value)}
                  {moneyRow("الإيراد (مستخلصات معتمدة)", r.revenue, true)}
                  {hasAdjustments ? (
                    <>
                      {moneyRow("إضافات (بنود إضافة معتمدة)", r.adjustments_additions)}
                      {moneyRow("خصومات (بنود خصم معتمدة)", r.adjustments_deductions)}
                      {moneyRow("صافي الإضافات والخصومات", r.adjustments_net, true)}
                      {moneyRow("الإيراد بعد الإضافات والخصومات", r.adjusted_revenue, true)}
                    </>
                  ) : null}
                  <tr>
                    <th>نسبة الفوترة من العقود</th>
                    <td>{billedPct.toFixed(1)}%</td>
                  </tr>
                  {moneyRow("محجوز الضمان المحتجز", r.retention_held)}
                  {moneyRow("محجوز الضمان المُفرج عنه", r.retention_released)}
                  {moneyRow("محجوز الضمان المتبقي", r.retention_remaining)}
                  {moneyRow("القابل للتحصيل (صافي + محجوز مُفرج)", r.collectible)}
                  {moneyRow("المحصَّل", r.collected)}
                  {moneyRow("المستحق المتبقي", r.outstanding, true)}
                  {moneyRow("تكلفة المواد (صرفيات مرحّلة)", r.materials_cost)}
                  {moneyRow("إتلاف/فاقد مواد", r.material_losses_cost)}
                  {moneyRow("المصروفات المباشرة", r.direct_expenses)}
                  {moneyRow("تكلفة مقاولي الباطن (نقدي + محجوز)", r.subcontractor_cost)}
                  {moneyRow("إجمالي التكلفة", r.total_cost, true)}
                  {moneyRow("الربح الإجمالي", r.gross_profit, true)}
                  <tr>
                    <th>هامش الربح</th>
                    <td><strong>{marginPct.toFixed(1)}%</strong></td>
                  </tr>
                  {hasAdjustments ? (
                    <>
                      {moneyRow("الربح بعد الإضافات والخصومات", r.profit_after_adjustments, true)}
                      <tr>
                        <th>هامش الربح بعد الإضافات والخصومات</th>
                        <td><strong>{adjMarginPct.toFixed(1)}%</strong></td>
                      </tr>
                    </>
                  ) : null}
                  {moneyRow("الميزانية", r.budget)}
                  {moneyRow("فرق الميزانية (ميزانية − تكلفة فعلية)", r.budget_variance)}
                </tbody>
              </table>
            </div>
            <p className="muted small">
              يُحسب الإيراد من المستخلصات المعتمدة والمدفوعة فقط، والتكاليف من الصرفيات
              والمصروفات ومدفوعات مقاولي الباطن المرحّلة فقط.
            </p>
          </Card>
        </>
      )}
      </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="project_cost_report"
          title="تقارير تكلفة المشاريع"
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
