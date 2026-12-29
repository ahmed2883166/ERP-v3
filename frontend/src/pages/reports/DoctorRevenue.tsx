// تقرير إيراد الأطباء: صف واحد لكل طبيب — الزيارات · إجمالي الكشف · الإيراد · الحصة.
// الأرقام من الموديول الطبي (زيارات وفواتير مرحّلة) بعملة الشركة الأساسية،
// والشاشة لا تحسب شيئًا بنفسها: الحصة محسوبة على الخادم من نسبة الطبيب.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";

interface DoctorRow {
  doctor_id: number;
  doctor_code: string;
  doctor_name: string;
  specialty: string;
  department_name: string;
  visits: number;
  invoices: number;
  examination_total: string;
  revenue: string;
  share_pct: string;
  share_amount: string;
}

interface DoctorRevenueData {
  company: number;
  date_from: string;
  date_to: string;
  branch_id?: number | null;
  branch_name?: string;
  rows: DoctorRow[];
  totals: {
    visits: number;
    invoices: number;
    examination_total: string;
    revenue: string;
    share_amount: string;
    doctor_count: number;
  };
}

interface DoctorOption {
  id: number;
  code: string;
  full_name_ar: string;
}

function fmtPctPlain(value: string | number | null | undefined): string {
  const n = typeof value === "string" ? parseFloat(value) : value;
  if (n == null || !Number.isFinite(n)) return "—";
  return `${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
}

export function DoctorRevenuePage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const [doctor, setDoctor] = useState("");
  const [showPrint, setShowPrint] = useState(false);

  const doctors = useLoad<DoctorOption[]>(
    () => apiGet<DoctorOption[]>(`/medical/doctors/?company=${companyId}`),
    [companyId],
  );
  const rep = useLoad<DoctorRevenueData>(
    () =>
      apiGet<DoctorRevenueData>(
        `/reports/doctor-revenue/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}` +
          (doctor ? `&doctor=${doctor}` : ""),
      ),
    [companyId, applied.from, applied.to, doctor],
  );
  const report = rep.data;
  const query =
    `company=${companyId}&date_from=${applied.from}&date_to=${applied.to}` + (doctor ? `&doctor=${doctor}` : "");

  return (
    <div>
      <PageHeader
        title="إيراد الأطباء"
        subtitle="عدد الزيارات وقيمة الكشف والإيراد وحصة كل طبيب عن الفترة — من بيانات العيادة المرحّلة"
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
          <label className="field">
            <span>الطبيب</span>
            <select value={doctor} onChange={(e) => setDoctor(e.target.value)}>
              <option value="">كل الأطباء</option>
              {(doctors.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.code} — {row.full_name_ar}
                </option>
              ))}
            </select>
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="النتيجة">
        <ReportToolbar path="/reports/doctor-revenue/" query={query} disabled={!report} onPrint={() => setShowPrint(true)} />
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : report.rows.length === 0 ? (
          <ReportEmpty
            from={applied.from}
            to={applied.to}
            hint="لا يوجد أطباء مسجلون في هذه الفترة — سجّل الطبيب بعلامة «طبيب» من شاشة الموظفين."
          />
        ) : (
          <>
            {report.branch_name && <p className="muted small">الفرع: {report.branch_name}</p>}
            <DataTable
              columns={[
                {
                  key: "doctor",
                  header: "الطبيب",
                  emphasis: "name",
                  wrap: true,
                  render: (r) => (
                    <span>
                      {r.doctor_name}
                      <span className="muted small" style={{ display: "block" }}>
                        {r.doctor_code}
                        {r.specialty ? ` · ${r.specialty}` : ""}
                      </span>
                    </span>
                  ),
                },
                { key: "visits", header: "الزيارات", numeric: true, render: (r) => String(r.visits) },
                { key: "invoices", header: "الفواتير", numeric: true, render: (r) => String(r.invoices) },
                {
                  key: "examination_total",
                  header: "إجمالي الكشف",
                  numeric: true,
                  render: (r) => fmtMoney(r.examination_total),
                },
                { key: "revenue", header: "الإيراد", numeric: true, emphasis: "total", render: (r) => fmtMoney(r.revenue) },
                { key: "share_pct", header: "نسبة الحصة", numeric: true, render: (r) => fmtPctPlain(r.share_pct) },
                {
                  key: "share_amount",
                  header: "حصة الطبيب",
                  numeric: true,
                  render: (r) => fmtMoney(r.share_amount),
                },
              ]}
              rows={report.rows}
              rowKey={(r) => r.doctor_id}
              searchable={false}
              tableClassName="table--mobile-cards"
              renderDetailRow={(r) => (
                <div className="report-detail-row">
                  <span>
                    <span className="muted">القسم: </span>
                    {r.department_name || "—"}
                  </span>
                  <span>
                    <span className="muted">حصة الطبيب: </span>
                    {fmtMoney(r.share_amount)} (<span dir="ltr">{fmtPctPlain(r.share_pct)}</span> من الكشف)
                  </span>
                </div>
              )}
              footer={[
                `الإجمالي (${report.totals.doctor_count} طبيب)`,
                String(report.totals.visits),
                String(report.totals.invoices),
                fmtMoney(report.totals.examination_total),
                fmtMoney(report.totals.revenue),
                "",
                fmtMoney(report.totals.share_amount),
              ]}
            />
            <p className="muted small">
              الإيراد = إجمالي فواتير الزيارات المرحّلة (كشف + بنود) بالعملة الأساسية. الحصة نسبة من
              إجمالي الكشف تُقرأ من ملف الطبيب، ولا تُصرف من المرتبات تلقائيًا.
            </p>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="doctor_revenue"
          title="تقرير إيراد الأطباء"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note="الزيارات غير الملغاة، والفواتير المرحّلة فقط، بالعملة الأساسية. الحصة = نسبة الطبيب × إجمالي الكشف."
          sections={[
            {
              columns: ["الكود", "الطبيب", "التخصص", "الزيارات", "الفواتير", "إجمالي الكشف", "الإيراد", "الحصة"],
              rows: report.rows.map((r) => [
                r.doctor_code,
                r.doctor_name,
                r.specialty || "—",
                String(r.visits),
                String(r.invoices),
                fmtMoney(r.examination_total),
                fmtMoney(r.revenue),
                fmtMoney(r.share_amount),
              ]),
              totalRow: [
                "",
                "الإجمالي",
                "",
                String(report.totals.visits),
                String(report.totals.invoices),
                fmtMoney(report.totals.examination_total),
                fmtMoney(report.totals.revenue),
                fmtMoney(report.totals.share_amount),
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
