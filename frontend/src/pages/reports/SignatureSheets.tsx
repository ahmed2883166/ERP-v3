// ══ النسخة النهائية الكاملة (٢٨/١٢/٢٠٢٦) — تشمل كل تعديلات اليوم ══
// ١) كشف المكافآت: مبلغ ثابت / نسبة من الأساسي / عدد أيام × أجر اليوم.
// ٢) كشف العلاوات: الأساس قبل · الزيادة · الأساس بعد · تاريخ السريان.
// ٣) كشف بدل العطلات (تاب ثالث): اسم · أيام العطلات التي حضرها · أجر اليوم · المستحق · توقيع.
// ٤) الثلاثة بطباعة ورقة التقارير + تصدير Excel من نفس الـtoolbar.
// كشوف التوقيعات (٢٨/١٢/٢٠٢٦): المكافآت والعلاوات وبدل العطلات — نفس شكل أوراق HR المعتمدة.
// مكافآت: اسم الموظف · الأساس (لو نسبة/أيام) · عدد الأيام (لو الطريقة أيام) · المستحق · توقيع.
// علاوات: اسم الموظف · الأساس قبل · الزيادة · الأساس بعد · تاريخ السريان · توقيع.
// بدل عطلات: اسم الموظف · عدد أيام العطلات التي حضرها · أجر اليوم · المستحق · توقيع.
// بلا كود ولا قسم ولا مسمى وظيفي — وطباعة على ورقة التقارير + تصدير Excel.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { Button } from "../../components/Button";
import { fmtDateArLong, fmtPeriodArLong } from "../../datesAr";

interface BonusRun {
  id: number;
  title: string;
  calculation: string;
  status: string;
}

interface Decision {
  id: number;
  title: string;
  status: string;
  effective_year: number;
  effective_month: number;
}

interface BonusSheet {
  run: { id: number; title: string; calculation: string; component_name: string } | null;
  mode: "fixed" | "percent" | "days";
  rows: { employee_name: string; basic: string; days: string; amount: string }[];
  totals: { amount: string; employee_count: number };
  notes: string[];
}

interface IncreaseSheet {
  decision: {
    id: number;
    title: string;
    effective_date: string;
    status: string;
  } | null;
  rows: {
    employee_name: string;
    previous_salary: string;
    increase: string;
    new_salary: string;
    effective_date: string;
  }[];
  totals: { previous: string; increase: string; new: string; employee_count: number };
  notes: string[];
}

interface HolidayRunOption {
  id: number;
  title: string;
  status: string;
}

interface HolidaySheet {
  run: { id: number; title: string; period_start: string; period_end: string; component_name: string } | null;
  rows: { employee_name: string; holiday_days: string; daily_rate: string; amount: string }[];
  totals: { amount: string; holiday_days: number; employee_count: number };
  notes: string[];
}

type Tab = "bonus" | "increase" | "holiday";

export default function SignatureSheetsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [tab, setTab] = useState<Tab>("bonus");
  const [runId, setRunId] = useState<number | null>(null);
  const [decisionId, setDecisionId] = useState<number | null>(null);
  const [holidayRunId, setHolidayRunId] = useState<number | null>(null);
  const [showPrint, setShowPrint] = useState(false);

  const runs = useLoad<BonusRun[]>(() => apiGet(`/hr/bonus-runs/?company=${companyId}`), [companyId]);
  const decisions = useLoad<Decision[]>(
    () => apiGet(`/hr/salary-increase-decisions/?company=${companyId}`),
    [companyId],
  );
  const holidayRuns = useLoad<HolidayRunOption[]>(
    () => apiGet(`/hr/holiday-allowance-runs/?company=${companyId}`),
    [companyId],
  );

  const bonusQuery = `company=${companyId}${runId ? `&run=${runId}` : ""}`;
  const increaseQuery = `company=${companyId}${decisionId ? `&decision=${decisionId}` : ""}`;
  const holidayQuery = `company=${companyId}${holidayRunId ? `&run=${holidayRunId}` : ""}`;

  const bonus = useLoad<BonusSheet | null>(
    () => (tab === "bonus" ? apiGet<BonusSheet>(`/reports/bonus-signature-sheet/?${bonusQuery}`) : Promise.resolve(null)),
    [tab, bonusQuery],
  );
  const increase = useLoad<IncreaseSheet | null>(
    () =>
      tab === "increase"
        ? apiGet<IncreaseSheet>(`/reports/salary-increase-signature-sheet/?${increaseQuery}`)
        : Promise.resolve(null),
    [tab, increaseQuery],
  );

  const holiday = useLoad<HolidaySheet | null>(
    () =>
      tab === "holiday"
        ? apiGet<HolidaySheet>(`/reports/holiday-allowance-signature-sheet/?${holidayQuery}`)
        : Promise.resolve(null),
    [tab, holidayQuery],
  );

  const bonusData = bonus.data;
  const increaseData = increase.data;
  const holidayData = holiday.data;
  const loading = tab === "bonus" ? bonus.loading : tab === "increase" ? increase.loading : holiday.loading;
  const error = tab === "bonus" ? bonus.error : tab === "increase" ? increase.error : holiday.error;

  return (
    <div>
      <PageHeader
        title="كشوف التوقيعات"
        subtitle="ورقة توقيع لكل موظف على ما استلمه: المكافآت والعلاوات — بلا كود ولا قسم ولا مسمى وظيفي"
      />
      <Card title="الكشف">
        <div className="row-actions" style={{ marginBottom: "0.75rem" }}>
          <Button
            variant={tab === "bonus" ? "primary" : "outline-secondary"}
            size="sm"
            type="button"
            onClick={() => setTab("bonus")}
          >
            كشف المكافآت
          </Button>
          <Button
            variant={tab === "increase" ? "primary" : "outline-secondary"}
            size="sm"
            type="button"
            onClick={() => setTab("increase")}
          >
            كشف العلاوات
          </Button>
          <Button
            variant={tab === "holiday" ? "primary" : "outline-secondary"}
            size="sm"
            type="button"
            onClick={() => setTab("holiday")}
          >
            كشف بدل العطلات
          </Button>
        </div>

        {tab === "bonus" ? (
          <div className="form-grid">
            <label className="field">
              <span>دورة المكافآت</span>
              <select
                value={runId ?? ""}
                onChange={(e) => setRunId(e.target.value ? Number(e.target.value) : null)}
              >
                <option value="">— اختر الدورة —</option>
                {(runs.data ?? []).map((run) => (
                  <option key={run.id} value={run.id}>
                    {run.title}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : tab === "increase" ? (
          <div className="form-grid">
            <label className="field">
              <span>قرار الزيادة</span>
              <select
                value={decisionId ?? ""}
                onChange={(e) => setDecisionId(e.target.value ? Number(e.target.value) : null)}
              >
                <option value="">— اختر القرار —</option>
                {(decisions.data ?? []).map((decision) => (
                  <option key={decision.id} value={decision.id}>
                    {decision.title} — {decision.effective_month}/{decision.effective_year}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : (
          <div className="form-grid">
            <label className="field">
              <span>دورة بدل العطلات</span>
              <select
                value={holidayRunId ?? ""}
                onChange={(e) => setHolidayRunId(e.target.value ? Number(e.target.value) : null)}
              >
                <option value="">— اختر الدورة —</option>
                {(holidayRuns.data ?? []).map((run) => (
                  <option key={run.id} value={run.id}>
                    {run.title}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}
      </Card>

      <Card title="النتيجة">
        {tab === "bonus" ? (
          <ReportToolbar
            path="/reports/bonus-signature-sheet/"
            query={bonusQuery}
            disabled={!bonusData?.run}
            onPrint={() => setShowPrint(true)}
          />
        ) : tab === "increase" ? (
          <ReportToolbar
            path="/reports/salary-increase-signature-sheet/"
            query={increaseQuery}
            disabled={!increaseData?.decision}
            onPrint={() => setShowPrint(true)}
          />
        ) : (
          <ReportToolbar
            path="/reports/holiday-allowance-signature-sheet/"
            query={holidayQuery}
            disabled={!holidayData?.run}
            onPrint={() => setShowPrint(true)}
          />
        )}
        {loading ? (
          <Loading />
        ) : error ? (
          <ErrorBox message={error} />
        ) : tab === "bonus" ? (
          !bonusData?.run ? (
            <EmptyState title="اختر دورة مكافآت لعرض الكشف." />
          ) : bonusData.rows.length === 0 ? (
            <EmptyState title="لا سطور في هذه الدورة." />
          ) : (
            <DataTable
              columns={[
                { key: "name", header: "اسم الموظف", text: true, render: (r) => r.employee_name },
                ...(bonusData.mode === "fixed"
                  ? []
                  : [
                      {
                        key: "basic",
                        header: "الأساسي",
                        numeric: true,
                        render: (r: { basic: string }) => (r.basic ? fmtMoney(r.basic) : "—"),
                      },
                    ]),
                ...(bonusData.mode === "days"
                  ? [{ key: "days", header: "عدد الأيام", numeric: true, render: (r: { days: string }) => r.days || "—" }]
                  : []),
                { key: "amount", header: "المستحق", numeric: true, render: (r) => fmtMoney(r.amount) },
                { key: "sign", header: "التوقيع", render: () => "" },
              ]}
              rows={bonusData.rows}
              rowKey={(r) => r.employee_name}
              searchable={false}
              tableClassName="table--excel"
              footer={[
                `الإجمالي (${bonusData.totals.employee_count} موظف)`,
                "",
                fmtMoney(bonusData.totals.amount),
                "",
              ]}
            />
          )
        ) : tab === "holiday" ? (
          !holidayData?.run ? (
            <EmptyState title="اختر دورة بدل عطلات لعرض الكشف." />
          ) : holidayData.rows.length === 0 ? (
            <EmptyState title="لا سطور في هذه الدورة." />
          ) : (
            <DataTable
              columns={[
                { key: "name", header: "اسم الموظف", text: true, render: (r) => r.employee_name },
                {
                  key: "days",
                  header: "أيام العطلات التي حضرها",
                  numeric: true,
                  render: (r) => r.holiday_days || "—",
                },
                {
                  key: "rate",
                  header: "أجر اليوم",
                  numeric: true,
                  render: (r) => (r.daily_rate ? fmtMoney(r.daily_rate) : "—"),
                },
                { key: "amount", header: "المستحق", numeric: true, render: (r) => fmtMoney(r.amount) },
                { key: "sign", header: "التوقيع", render: () => "" },
              ]}
              rows={holidayData.rows}
              rowKey={(r) => r.employee_name}
              searchable={false}
              tableClassName="table--excel"
              footer={[
                `الإجمالي (${holidayData.totals.employee_count} موظف)`,
                String(holidayData.totals.holiday_days),
                "",
                fmtMoney(holidayData.totals.amount),
                "",
              ]}
            />
          )
        ) : !increaseData?.decision ? (
          <EmptyState title="اختر قرار زيادة لعرض الكشف." />
        ) : increaseData.rows.length === 0 ? (
          <EmptyState title="لا موظفين في هذا القرار." />
        ) : (
          <DataTable
            columns={[
              { key: "name", header: "اسم الموظف", text: true, render: (r) => r.employee_name },
              { key: "prev", header: "الأساس قبل", numeric: true, render: (r) => fmtMoney(r.previous_salary) },
              { key: "inc", header: "الزيادة", numeric: true, render: (r) => fmtMoney(r.increase) },
              { key: "new", header: "الأساس بعد", numeric: true, render: (r) => fmtMoney(r.new_salary) },
              { key: "eff", header: "تاريخ السريان", render: (r) => fmtDateArLong(r.effective_date) },
              { key: "sign", header: "التوقيع", render: () => "" },
            ]}
            rows={increaseData.rows}
            rowKey={(r) => r.employee_name}
            searchable={false}
            tableClassName="table--excel"
            footer={[
              `الإجمالي (${increaseData.totals.employee_count} موظف)`,
              fmtMoney(increaseData.totals.previous),
              fmtMoney(increaseData.totals.increase),
              fmtMoney(increaseData.totals.new),
              "",
              "",
            ]}
          />
        )}
      </Card>

      {showPrint && tab === "bonus" && bonusData?.run && (
        <ReportPrint
          docType="bonus_signature_sheet"
          title={`كشف توقيعات مكافآت — ${bonusData.run.title}`}
          note={bonusData.notes.join(" ")}
          sections={[
            {
              columns:
                bonusData.mode === "fixed"
                  ? ["اسم الموظف", "المستحق", "التوقيع"]
                  : bonusData.mode === "days"
                    ? ["اسم الموظف", "الأساسي", "عدد الأيام", "المستحق", "التوقيع"]
                    : ["اسم الموظف", "الأساسي", "المستحق", "التوقيع"],
              rows: bonusData.rows.map((r) =>
                bonusData.mode === "fixed"
                  ? [r.employee_name, fmtMoney(r.amount), ""]
                  : bonusData.mode === "days"
                    ? [r.employee_name, r.basic ? fmtMoney(r.basic) : "—", r.days || "—", fmtMoney(r.amount), ""]
                    : [r.employee_name, r.basic ? fmtMoney(r.basic) : "—", fmtMoney(r.amount), ""],
              ),
              totalRow:
                bonusData.mode === "fixed"
                  ? ["الإجمالي", fmtMoney(bonusData.totals.amount), ""]
                  : bonusData.mode === "days"
                    ? ["الإجمالي", "", "", fmtMoney(bonusData.totals.amount), ""]
                    : ["الإجمالي", "", fmtMoney(bonusData.totals.amount), ""],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
      {showPrint && tab === "holiday" && holidayData?.run && (
        <ReportPrint
          docType="holiday_allowance_signature_sheet"
          title={`كشف توقيعات بدل العطلات — ${holidayData.run.title}`}
          period={fmtPeriodArLong(holidayData.run.period_start, holidayData.run.period_end)}
          note={holidayData.notes.join(" ")}
          sections={[
            {
              columns: ["اسم الموظف", "أيام العطلات التي حضرها", "أجر اليوم", "المستحق", "التوقيع"],
              rows: holidayData.rows.map((r) => [
                r.employee_name,
                r.holiday_days || "—",
                r.daily_rate ? fmtMoney(r.daily_rate) : "—",
                fmtMoney(r.amount),
                "",
              ]),
              totalRow: [
                "الإجمالي",
                String(holidayData.totals.holiday_days),
                "",
                fmtMoney(holidayData.totals.amount),
                "",
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
      {showPrint && tab === "increase" && increaseData?.decision && (
        <ReportPrint
          docType="salary_increase_signature_sheet"
          title={`كشف توقيعات علاوات — ${increaseData.decision.title}`}
          period={fmtPeriodArLong(increaseData.decision.effective_date, increaseData.decision.effective_date)}
          note={increaseData.notes.join(" ")}
          sections={[
            {
              columns: ["اسم الموظف", "الأساس قبل", "الزيادة", "الأساس بعد", "تاريخ السريان", "التوقيع"],
              rows: increaseData.rows.map((r) => [
                r.employee_name,
                fmtMoney(r.previous_salary),
                fmtMoney(r.increase),
                fmtMoney(r.new_salary),
                fmtDateArLong(r.effective_date),
                "",
              ]),
              totalRow: [
                "الإجمالي",
                fmtMoney(increaseData.totals.previous),
                fmtMoney(increaseData.totals.increase),
                fmtMoney(increaseData.totals.new),
                "",
                "",
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
