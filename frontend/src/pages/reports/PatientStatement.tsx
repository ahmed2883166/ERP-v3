// كشف حساب مريض: كل زيارة مفوترة وتحصيل من المريض برصيد جاري.
// الحركة على حصة المريض وحدها؛ حصة التأمين عمود للعلم بلا أثر على الرصيد.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { fmtPeriodArLong } from "../../datesAr";
import { searchParam } from "../../deepLink";
import { monthStart, today } from "../commercial";

interface PatientOption {
  id: number;
  name: string;
  phone?: string;
}

interface StatementRow {
  date: string;
  kind: "invoice" | "payment";
  kind_ar: string;
  reference: string;
  description: string;
  debit: string;
  credit: string;
  balance: string;
  insurance_share: string;
}

interface PatientStatementData {
  patient_id: number;
  patient_name: string;
  patient_phone: string;
  date_from: string;
  date_to: string;
  opening_balance: string;
  total_charged: string;
  total_paid: string;
  closing_balance: string;
  insurance_share_total: string;
  visit_count: number;
  rows: StatementRow[];
  reconciliation: {
    aging_due: string;
    aging_advances: string;
    aging_net: string;
    difference: string;
    note_ar: string;
  };
  note_ar: string;
  read_only: boolean;
}

export function PatientStatementPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // الرابط بيوصل من بطاقة المريض في «الأطراف»: ?patient=<id> — الكشف يفتح
  // على نفس المريض بدل ما المستخدم يعيد اختياره (نفس سلوك كشف العميل).
  const linkedPatient = Number(searchParam("patient") ?? "") || "";
  const [patientId, setPatientId] = useState<number | "">(linkedPatient);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState<{ patient: number | ""; from: string; to: string }>({
    patient: linkedPatient,
    from: monthStart(),
    to: today(),
  });

  const patients = useLoad<PatientOption[]>(
    () => apiGet<PatientOption[]>(`/medical/patients/?company=${companyId}`),
    [companyId],
  );

  const rep = useLoad<PatientStatementData | null>(
    () =>
      applied.patient
        ? apiGet<PatientStatementData>(
            `/reports/patient-statement/?company=${companyId}&patient=${applied.patient}&date_from=${applied.from}&date_to=${applied.to}`,
          )
        : Promise.resolve(null),
    [companyId, applied.patient, applied.from, applied.to],
  );
  const report = rep.data;

  return (
    <div>
      {!embedded && (

      <PageHeader
        title="كشف حساب مريض"
        subtitle="الزيارات المفوترة والتحصيلات والرصيد الجاري — على حصة المريض وحدها"
      />
      )}
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>المريض</span>
            <select
              value={patientId}
              onChange={(event) => setPatientId(event.target.value ? Number(event.target.value) : "")}
            >
              <option value="">— اختر المريض —</option>
              {(patients.data ?? []).map((patient) => (
                <option key={patient.id} value={patient.id}>
                  {patient.name}
                  {patient.phone ? ` — ${patient.phone}` : ""}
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
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied({ patient: patientId, from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="حركة الحساب">
        {applied.patient ? (
          <ReportToolbar
            path="/reports/patient-statement/"
            query={`company=${companyId}&patient=${applied.patient}&date_from=${applied.from}&date_to=${applied.to}`}
            disabled={!report}
            onPrint={() => setShowPrint(true)}
          />
        ) : null}
        {report?.note_ar?.trim() ? <div className="notice-box">{report.note_ar}</div> : null}
        {!applied.patient ? (
          <p className="muted">اختر المريض لعرض كشف حسابه.</p>
        ) : rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState title="لا توجد بيانات." />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>رصيد افتتاحي</span>
                <strong>{fmtMoney(report.opening_balance)}</strong>
              </div>
              <div className="kpi">
                <span>فواتير الفترة</span>
                <strong>{fmtMoney(report.total_charged)}</strong>
              </div>
              <div className="kpi">
                <span>تحصيلات الفترة</span>
                <strong>{fmtMoney(report.total_paid)}</strong>
              </div>
              <div className="kpi">
                <span>الرصيد الختامي</span>
                <strong>{fmtMoney(report.closing_balance)}</strong>
              </div>
              <div className="kpi">
                <span>عدد الزيارات</span>
                <strong>{Number(report.visit_count).toLocaleString("en-US")}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد بيانات بعد.</p>
            ) : (
              <DataTable
                columns={[
                  { key: "date", header: "التاريخ", date: true, render: (row) => fmtDateDMY(row.date) },
                  { key: "kind_ar", header: "المستند", width: "8rem", render: (row) => row.kind_ar },
                  { key: "reference", header: "الرقم", className: "nowrap", width: "7rem", render: (row) => row.reference },
                  { key: "description", header: "البيان", text: true, render: (row) => row.description },
                  { key: "debit", header: "مدين", numeric: true, render: (row) => fmtMoney(row.debit) },
                  { key: "credit", header: "دائن", numeric: true, render: (row) => fmtMoney(row.credit) },
                  { key: "balance", header: "الرصيد", numeric: true, render: (row) => fmtMoney(row.balance) },
                  {
                    key: "insurance_share",
                    header: "حصة التأمين",
                    numeric: true,
                    render: (row) => fmtMoney(row.insurance_share),
                  },
                ]}
                rows={report.rows}
                rowKey={(row, index) => `${row.kind}-${row.reference}-${index}`}
                searchable={false}
                footer={[
                  "الإجمالي",
                  null,
                  null,
                  "الرصيد الختامي",
                  fmtMoney(report.total_charged),
                  fmtMoney(report.total_paid),
                  fmtMoney(report.closing_balance),
                  fmtMoney(report.insurance_share_total),
                ]}
              />
            )}

            <div className="notice-box">
              {report.reconciliation.note_ar} مستحق أعمار الذمم:{" "}
              {fmtMoney(report.reconciliation.aging_due)} — دفعات مقدمة:{" "}
              {fmtMoney(report.reconciliation.aging_advances)} — الفرق:{" "}
              {fmtMoney(report.reconciliation.difference)}.
            </div>
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="patient_statement"
          title={`كشف حساب مريض — ${report.patient_name}`}
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.note_ar}
          sections={[
            {
              columns: ["التاريخ", "المستند", "الرقم", "البيان", "مدين", "دائن", "الرصيد", "حصة التأمين"],
              rows: report.rows.map((row) => [
                fmtDateDMY(row.date),
                row.kind_ar,
                row.reference,
                row.description,
                fmtMoney(row.debit),
                fmtMoney(row.credit),
                fmtMoney(row.balance),
                fmtMoney(row.insurance_share),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                `رصيد افتتاحي ${fmtMoney(report.opening_balance)}`,
                fmtMoney(report.total_charged),
                fmtMoney(report.total_paid),
                fmtMoney(report.closing_balance),
                fmtMoney(report.insurance_share_total),
              ],
              numericFrom: 4,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
