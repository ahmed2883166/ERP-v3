// تقرير التأمينات الاجتماعية حسب البلد (من النواة).
// مصر: تأمينات اجتماعية. السعودية: GOSI — سعودي وغير سعودي بنسب مختلفة.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type Company,
} from "../../api";
import { useAuth } from "../../auth";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface InsuranceRow {
  employee_code: string;
  employee_name: string;
  is_saudi_national: boolean;
  cycle_id: number;
  period_start: string;
  period_end: string;
  insurance_base: string | null;
  insurance_wage: string | null;
  min_base: string;
  max_base: string;
  employee_rate: string;
  employer_rate: string;
  employee_share: string;
  employer_share: string;
}

interface SocialInsuranceData {
  company: number;
  country: string;
  country_name_ar: string;
  date_from: string;
  date_to: string;
  system_name_ar: string;
  note_ar: string;
  rows: InsuranceRow[];
  totals: {
    employee_share: string;
    employer_share: string;
    total: string;
    employee_count: number;
    cycle_count: number;
  };
}

export function SocialInsurancePage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [showPrint, setShowPrint] = useState(false);
  const [dateTo, setDateTo] = useState(today());
  const [applied, setApplied] = useState({ from: monthStart(), to: today() });
  const rep = useLoad(async () => {
    const [report, companies] = await Promise.all([
      apiGet<SocialInsuranceData>(
        `/reports/social-insurance/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
      apiGet<Company[]>(`/core/companies/`),
    ]);
    const company = companies.find((c) => c.id === companyId);
    return { report, country: company?.country ?? report.country };
  }, [companyId, applied.from, applied.to]);
  const report = rep.data?.report;
  // سطر تفاصيل تحت الصف للأعمدة الزايدة (بلا تمرير أفقي).
  const [openRows, setOpenRows] = useState<Set<number>>(new Set());
  const toggleRow = (id: number) =>
    setOpenRows((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const country = rep.data?.country;
  return (
    <div>
      <PageHeader
        title="تقرير التأمينات الاجتماعية"
        subtitle={
          (country === "SA"
            ? "السعودية — GOSI (سعودي وغير سعودي)"
            : "مصر — التأمينات الاجتماعية (من دورات المرتبات المعتمدة فقط)") +
          " · النسب وحدود الأجر تُعدَّل من «إعدادات التأمينات الاجتماعية»"
        }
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
            <Button variant="primary" type="button" onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="النتيجة">
        <ReportToolbar
          path="/reports/social-insurance/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />

        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : report.rows.length === 0 ? (
          <ReportEmpty from={applied.from} to={applied.to} hint="لا توجد دورات مرتبات معتمدة في هذه الفترة — اعتمد دورة مرتبات أولًا أو وسّع الفترة." />
        ) : (
          <>
            <p className="muted">{report.system_name_ar}</p>
            <DataTable
              searchable={false}
              columns={[
                {
                  key: "employee",
                  header: "الموظف",
                  emphasis: "name",
                  render: (r) => r.employee_name,
                  secondary: (r) => r.employee_code,
                },
                ...(country === "SA"
                  ? [
                      {
                        key: "nationality",
                        header: "الجنسية",
                        width: "7rem",
                        render: (r: (typeof report.rows)[number]) =>
                          r.is_saudi_national ? "سعودي" : "غير سعودي",
                      },
                    ]
                  : []),
                {
                  key: "period",
                  header: "الدورة",
                  className: "nowrap",
                  width: "9rem",
                  render: (r) => `${r.period_start} ← ${r.period_end}`,
                },
                {
                  key: "insurance_wage",
                  header: "الأجر التأميني",
                  numeric: true,
                  render: (r) => (r.insurance_wage == null ? "—" : fmtMoney(r.insurance_wage)),
                },
                {
                  key: "insurance_base",
                  header: "الأجر الخاضع",
                  numeric: true,
                  render: (r) => (r.insurance_base == null ? "—" : fmtMoney(r.insurance_base)),
                },
                {
                  key: "employee_share",
                  header: "حصة الموظف",
                  numeric: true,
                  render: (r) => fmtMoney(r.employee_share),
                },
                {
                  key: "employer_share",
                  header: "حصة صاحب العمل",
                  numeric: true,
                  emphasis: "total",
                  render: (r) => fmtMoney(r.employer_share),
                },
                {
                  key: "details",
                  header: "",
                  width: "3.5rem",
                  render: (r) => (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      aria-expanded={openRows.has(r.cycle_id)}
                      aria-label={openRows.has(r.cycle_id) ? "إخفاء النسب" : "النسب"}
                      onClick={() => toggleRow(r.cycle_id)}
                    >
                      {openRows.has(r.cycle_id) ? "▾" : "▸"}
                    </button>
                  ),
                },
              ]}
              rows={report.rows}
              rowKey={(r) => `${r.cycle_id}-${r.employee_code}`}
              renderDetailRow={(r) =>
                openRows.has(r.cycle_id) ? (
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(14rem, 1fr))",
                      gap: "0.35rem 1.5rem",
                    }}
                  >
                    <span>
                      <span className="muted">نسبة الموظف: </span>
                      <strong>{r.employee_rate}%</strong>
                    </span>
                    <span>
                      <span className="muted">نسبة صاحب العمل: </span>
                      <strong>{r.employer_rate}%</strong>
                    </span>
                  </div>
                ) : null
              }
              footer={[
                `الإجمالي (${report.totals.employee_count} موظف — ${report.totals.cycle_count} دورة)`,
                ...(country === "SA" ? [null] : []),
                null,
                null,
                null,
                fmtMoney(report.totals.employee_share),
                fmtMoney(report.totals.employer_share),
                null,
              ]}
            />
            <p className="muted">
              {report.note_ar} الإجمالي الكلي: {fmtMoney(report.totals.total)}
            </p>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="social_insurance"
          title="تقرير التأمينات الاجتماعية"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.note_ar}
          sections={[
            {
              columns: ["الموظف", "الفترة", "الأجر التأميني", "الأجر الخاضع", "حصة الموظف", "حصة صاحب العمل"],
              rows: report.rows.map((r) => [
                `${r.employee_code} — ${r.employee_name}`,
                `${r.period_start} ← ${r.period_end}`,
                r.insurance_wage == null ? "—" : fmtMoney(r.insurance_wage),
                r.insurance_base == null ? "—" : fmtMoney(r.insurance_base),
                fmtMoney(r.employee_share),
                fmtMoney(r.employer_share),
              ]),
              totalRow: ["الإجمالي", `${report.totals.employee_count} موظف`, "", "", fmtMoney(report.totals.employee_share), fmtMoney(report.totals.employer_share)],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}

    </div>
  );
}
