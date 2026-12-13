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
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { ReportPrint } from "../../components/ReportPrint";
import { fmtPeriodArLong } from "../../datesAr";
import { monthStart, today } from "../commercial";
import { ReportExport } from "../../components/ReportExport";
import { DateInput } from "../../components/DateInput";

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
  const country = rep.data?.country;
  return (
    <div>
      <PageHeader
        title="التأمينات الاجتماعية"
        subtitle={
          country === "SA"
            ? "السعودية — GOSI (سعودي وغير سعودي)"
            : "مصر — التأمينات الاجتماعية (من دورات المرتبات المعتمدة فقط)"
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
            <ReportExport
              path="/reports/social-insurance/"
              query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
              disabled={!report}
            />
            <button
              className="btn btn-primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </button>
          </div>
        </div>
      </Card>
      <Card title="النتيجة">
          <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
            <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
              طباعة التقرير
            </button>
          </div>

        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <p className="muted">لا توجد بيانات.</p>
        ) : report.rows.length === 0 ? (
          <ReportEmpty from={applied.from} to={applied.to} hint="لا توجد دورات مرتبات معتمدة في هذه الفترة — اعتمد دورة مرتبات أولًا أو وسّع الفترة." />
        ) : (
          <>
            <p className="muted">{report.system_name_ar}</p>
            <div className="row-actions no-print" style={{ marginBottom: "0.75rem" }}>
              <button type="button" className="btn btn-outline-secondary" onClick={() => setShowPrint(true)}>
                طباعة التقرير
              </button>
            </div>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الموظف</th>
                    {country === "SA" && <th>الجنسية</th>}
                    <th>الدورة</th>
                    <th>الأجر التأميني</th>
                    <th>الأجر الخاضع</th>
                    <th>نسبة الموظف %</th>
                    <th>نسبة صاحب العمل %</th>
                    <th>حصة الموظف</th>
                    <th>حصة صاحب العمل</th>
                  </tr>
                </thead>
                <tbody>
                  {report.rows.map((r) => (
                    <tr key={`${r.cycle_id}-${r.employee_code}`}>
                      <td>
                        {r.employee_name} ({r.employee_code})
                      </td>
                      {country === "SA" && (
                        <td>{r.is_saudi_national ? "سعودي" : "غير سعودي"}</td>
                      )}
                      <td>
                        {r.period_start} ← {r.period_end}
                      </td>
                      <td>{r.insurance_wage == null ? "—" : fmtMoney(r.insurance_wage)}</td>
                      <td>{r.insurance_base == null ? "—" : fmtMoney(r.insurance_base)}</td>
                      <td>{r.employee_rate}</td>
                      <td>{r.employer_rate}</td>
                      <td>{fmtMoney(r.employee_share)}</td>
                      <td>{fmtMoney(r.employer_share)}</td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={country === "SA" ? 7 : 6}>
                      <strong>
                        الإجمالي ({report.totals.employee_count} موظف —{" "}
                        {report.totals.cycle_count} دورة)
                      </strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.totals.employee_share)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.totals.employer_share)}</strong>
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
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
