// تقرير دورة مرتبات مجمّع: رأس بالدورة (الفترة/الفرع/الحالة) وإجماليات
// (استحقاقات · استقطاعات · تأمينات · ضريبة · صافي · عدد الموظفين) وتفصيل بالبنود.
// كل رقم من حقول نتيجة الدورة المخزّنة نفسها التي تُرحَّل بها — لا إعادة حساب.
import { useEffect, useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface PayrollCycle {
  id: number;
  period_start: string;
  period_end: string;
  payment_date?: string;
  status: string;
}

interface CycleRow {
  employee_id: number;
  employee_code: string;
  employee_name: string;
  department_name: string;
  branch_name: string;
  earnings: string;
  deductions: string;
  insurance_employee: string;
  tax: string;
  employer_share: string;
  net_pay: string;
}

interface CycleItem {
  kind: string;
  kind_label: string;
  name: string;
  amount: string;
}

interface CycleData {
  company: number;
  cycle: {
    id: number;
    period_start: string;
    period_end: string;
    payment_date: string;
    status: string;
    status_label: string;
    rule_set_name: string;
  } | null;
  branch_id: number | null;
  branch_name: string;
  rows: CycleRow[];
  items: CycleItem[];
  totals: {
    earnings: string;
    deductions: string;
    insurance_employee: string;
    tax: string;
    employer_share: string;
    net_pay: string;
    employee_count: number;
  };
  notes: string[];
}

export default function PayrollCycleReportPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [cycleId, setCycleId] = useState<number | null>(null);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const [showPrint, setShowPrint] = useState(false);

  const cycles = useLoad<PayrollCycle[]>(
    () => apiGet<PayrollCycle[]>(`/hr/payroll-cycles/?company=${companyId}`),
    [companyId],
  );

  useEffect(() => {
    if (cycleId !== null) return;
    const list = cycles.data ?? [];
    const first = list.find((c) => c.status !== "draft") ?? list[0];
    if (first) setCycleId(first.id);
  }, [cycles.data, cycleId]);

  const query =
    `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}` + (cycleId ? `&cycle=${cycleId}` : "");

  const rep = useLoad<CycleData>(() => apiGet<CycleData>(`/reports/payroll-cycle-report/?${query}`), [query]);
  const report = rep.data;
  const cycle = report?.cycle ?? null;
  const totals = report?.totals;
  // صفوف الإجماليات: «عدد الموظفين» عدد لا مبلغ، فلا يُمرَّر على تنسيق المال.
  const summary = [
    { label: "إجمالي الاستحقاقات", value: totals?.earnings ?? "0", money: true },
    { label: "الاستقطاعات (منها التأمينات والضريبة)", value: totals?.deductions ?? "0", money: true },
    { label: "منها: تأمينات الموظف", value: totals?.insurance_employee ?? "0", money: true },
    { label: "منها: ضريبة كسب العمل", value: totals?.tax ?? "0", money: true },
    { label: "حصة صاحب العمل (خارج الاستقطاعات)", value: totals?.employer_share ?? "0", money: true },
    { label: "صافي المستحق", value: totals?.net_pay ?? "0", money: true },
    { label: "عدد الموظفين", value: String(totals?.employee_count ?? 0), money: false },
  ];

  return (
    <div>
      <PageHeader
        title="تقرير دورة مرتبات مجمّع"
        subtitle="إجماليات الدورة وتفصيل بنودها وموظفيها — من النتائج المخزّنة التي رُحّلت بها"
      />
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>الدورة</span>
            <select value={cycleId ?? ""} onChange={(e) => setCycleId(e.target.value ? Number(e.target.value) : null)}>
              <option value="">أحدث دورة في الفترة</option>
              {(cycles.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {fmtPeriodArLong(row.period_start, row.period_end)}
                </option>
              ))}
            </select>
          </label>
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
      <Card title="النتيجة">
        <ReportToolbar
          path="/reports/payroll-cycle-report/"
          query={query}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : !cycle ? (
          <EmptyState title="لا توجد دورة مرتبات مطابقة — اختر دورة أو وسّع الفترة." />
        ) : (
          <>
            <div className="muted small" style={{ marginBottom: "0.75rem" }}>
              الدورة: {fmtPeriodArLong(cycle.period_start, cycle.period_end)} · الصرف:{" "}
              {cycle.payment_date ? fmtPeriodArLong(cycle.payment_date, cycle.payment_date) : "—"} · الحالة:{" "}
              {cycle.status_label} · الفرع: {report.branch_name || "كل الفروع"}
            </div>
            <DataTable
              columns={[
                { key: "label", header: "البند" },
                {
                  key: "value",
                  header: "المبلغ",
                  numeric: true,
                  render: (r) => (r.money ? fmtMoney(r.value) : r.value),
                },
              ]}
              rows={summary}
              rowKey={(r) => r.label}
              searchable={false}
            />
            <h3 className="card-subtitle" style={{ marginTop: "1rem" }}>
              تفصيل بالبنود
            </h3>
            <DataTable
              columns={[
                { key: "kind_label", header: "النوع" },
                { key: "name", header: "البند" },
                { key: "amount", header: "المبلغ", numeric: true, render: (r) => fmtMoney(r.amount) },
              ]}
              rows={report.items}
              rowKey={(r) => `${r.kind}-${r.name}`}
              searchable={false}
            />
            <h3 className="card-subtitle" style={{ marginTop: "1rem" }}>
              الموظفون
            </h3>
            <DataTable
              columns={[
                {
                  key: "employee",
                  header: "الموظف",
                  emphasis: "name",
                  wrap: true,
                  render: (r) => (
                    <span>
                      {r.employee_name}
                      <span className="muted small" style={{ display: "block" }}>
                        {r.employee_code}
                      </span>
                    </span>
                  ),
                },
                { key: "earnings", header: "الاستحقاقات", numeric: true, render: (r) => fmtMoney(r.earnings) },
                { key: "deductions", header: "الاستقطاعات", numeric: true, render: (r) => fmtMoney(r.deductions) },
                { key: "net_pay", header: "الصافي", numeric: true, emphasis: "total", render: (r) => fmtMoney(r.net_pay) },
              ]}
              rows={report.rows}
              rowKey={(r) => r.employee_id}
              searchable={false}
              tableClassName="table--mobile-cards"
              footer={[
                `الإجمالي (${totals?.employee_count ?? 0} موظف)`,
                fmtMoney(totals?.earnings ?? "0"),
                fmtMoney(totals?.deductions ?? "0"),
                fmtMoney(totals?.net_pay ?? "0"),
              ]}
            />
            {report.notes.map((note) => (
              <p key={note} className="muted small">
                {note}
              </p>
            ))}
          </>
        )}
      </Card>
      {showPrint && report && cycle && (
        <ReportPrint
          docType="payroll_cycle_report"
          title="تقرير دورة مرتبات مجمّع"
          period={fmtPeriodArLong(cycle.period_start, cycle.period_end)}
          note={report.notes.join(" ")}
          sections={[
            {
              title: "الإجماليات",
              columns: ["البند", "المبلغ"],
              rows: [
                ["إجمالي الاستحقاقات", fmtMoney(totals?.earnings ?? "0")],
                ["الاستقطاعات (منها التأمينات والضريبة)", fmtMoney(totals?.deductions ?? "0")],
                ["منها: تأمينات الموظف", fmtMoney(totals?.insurance_employee ?? "0")],
                ["منها: ضريبة كسب العمل", fmtMoney(totals?.tax ?? "0")],
                ["حصة صاحب العمل (خارج الاستقطاعات)", fmtMoney(totals?.employer_share ?? "0")],
                ["صافي المستحق", fmtMoney(totals?.net_pay ?? "0")],
                ["عدد الموظفين", String(totals?.employee_count ?? 0)],
              ],
            },
            {
              title: "تفصيل بالبنود",
              columns: ["النوع", "البند", "المبلغ"],
              rows: report.items.map((item) => [item.kind_label, item.name, fmtMoney(item.amount)]),
            },
            {
              title: "الموظفون",
              columns: ["الكود", "الموظف", "الاستحقاقات", "الاستقطاعات", "الصافي"],
              rows: report.rows.map((row) => [
                row.employee_code,
                row.employee_name,
                fmtMoney(row.earnings),
                fmtMoney(row.deductions),
                fmtMoney(row.net_pay),
              ]),
              totalRow: [
                "",
                `الإجمالي (${totals?.employee_count ?? 0} موظف)`,
                fmtMoney(totals?.earnings ?? "0"),
                fmtMoney(totals?.deductions ?? "0"),
                fmtMoney(totals?.net_pay ?? "0"),
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
