// التزامات مقاولي الباطن لكل عقد: المستحق على 2000 والمحجوز على 2300،
// منفصلة بصريًا عن تقرير أعمار الذمم الدائنة للموردين العاديين.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import {
  Card,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
} from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { EmptyState } from "../../components/EmptyState";

interface SubcontractorPayableRow {
  contract_id: number;
  contract_number: string;
  title: string;
  subcontractor: string;
  subcontractor_id: number;
  supplier_id: number;
  project: string;
  status: string;
  contract_amount: string;
  certified: string;
  outstanding: string;
  retention_held: string;
}

interface SubcontractorPayablesData {
  kind: string;
  label: string;
  count: number;
  total_outstanding: string;
  total_ledger_payable?: string;
  total_retention_held: string;
  rows: SubcontractorPayableRow[];
  read_only: boolean;
}

function statusTone(status: string): BadgeTone {
  switch (status) {
    case "ACTIVE":
      return "green";
    case "COMPLETED":
      return "blue";
    case "DRAFT":
      return "amber";
    case "CANCELLED":
      return "red";
    default:
      return "grey";
  }
}

function statusLabel(status: string): string {
  switch (status) {
    case "DRAFT":
      return "مسودة";
    case "ACTIVE":
      return "ساري";
    case "COMPLETED":
      return "منتهي";
    case "CANCELLED":
      return "ملغى";
    default:
      return status;
  }
}

export function SubcontractorPayablesPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [showPrint, setShowPrint] = useState(false);

  const rep = useLoad<SubcontractorPayablesData>(
    () =>
      apiGet<SubcontractorPayablesData>(
        `/reports/subcontractor-payables/?company=${companyId}`,
      ),
    [companyId],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="التزامات مقاولي الباطن"
        subtitle="المستحق على 2000 والمحجوز على 2300 لكل عقد — منفصل عن تقرير الموردين العاديين"
      />
      <Card title="التزامات العقود">
        <ReportToolbar
          path="/reports/subcontractor-payables/"
          query={`company=${companyId}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        <div className="notice-box">
          هذا التقرير منفصل عن أعمار الذمم الدائنة للموردين — لا يُجمع معه،
          لأن التزام مقاول الباطن يُقيَّد على حساب الموردين 2000
        </div>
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
                <span>عدد العقود</span>
                <strong>{report.count}</strong>
              </div>
              <div className="kpi">
                <span>باقي قيمة العقود (غير معتمد بعد)</span>
                <strong>{fmtMoney(report.total_outstanding)}</strong>
              </div>
              <div className="kpi">
                <span>المستحق الدفتري (2000)</span>
                <strong>{fmtMoney(report.total_ledger_payable ?? 0)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي المحجوز</span>
                <strong>{fmtMoney(report.total_retention_held)}</strong>
              </div>
            </div>
            {report.rows.length === 0 ? (
              <p className="muted">لا عقود مقاولي باطن.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>العقد</th>
                      <th>المشروع</th>
                      <th>المقاول</th>
                      <th>حالة العقد</th>
                      <th className="num">قيمة العقد</th>
                      <th className="num">المعتمد</th>
                      <th className="num">المستحق (2000)</th>
                      <th className="num">المحجوز (2300)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.rows.map((row) => (
                      <tr key={row.contract_id}>
                        <td>
                          <div className="nowrap">{row.contract_number}</div>
                          <div className="muted">{row.title}</div>
                        </td>
                        <td>{row.project}</td>
                        <td>{row.subcontractor}</td>
                        <td>
                          <StatusBadge tone={statusTone(row.status)} dot>
                            {statusLabel(row.status)}
                          </StatusBadge>
                        </td>
                        <td className="num">
                          {fmtMoney(row.contract_amount)}
                        </td>
                        <td className="num">{fmtMoney(row.certified)}</td>
                        <td className="num">{fmtMoney(row.outstanding)}</td>
                        <td className="num">
                          {fmtMoney(row.retention_held)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="subcontractor_payables"
          title="التزامات مقاولي الباطن"
          note="هذا التقرير منفصل عن أعمار الذمم الدائنة للموردين — لا يُجمع معه، لأن التزام مقاول الباطن يُقيَّد على حساب الموردين 2000"
          sections={[
            {
              columns: [
                "العقد",
                "المشروع",
                "المقاول",
                "حالة العقد",
                "قيمة العقد",
                "المعتمد",
                "المستحق (2000)",
                "المحجوز (2300)",
              ],
              rows: report.rows.map((row) => [
                `${row.contract_number} — ${row.title}`,
                row.project,
                row.subcontractor,
                statusLabel(row.status),
                fmtMoney(row.contract_amount),
                fmtMoney(row.certified),
                fmtMoney(row.outstanding),
                fmtMoney(row.retention_held),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                "",
                "",
                "",
                fmtMoney(report.total_outstanding),
                fmtMoney(report.total_retention_held),
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
