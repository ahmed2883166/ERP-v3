// التزامات مقاولي الباطن لكل عقد: المستحق على 2000 والمحجوز على 2300،
// منفصلة بصريًا عن تقرير أعمار الذمم الدائنة للموردين العاديين.
import { useState } from "react";
import { DetailLine, WideTableToggle, useWideTable } from "../../components/WideTable";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import {
  Card,
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
  type DataTableColumn,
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

  const { wide, toggle } = useWideTable();
  // «مين / كام» على الشاشة (المقاول والمستحق)، والوسطاء في سطر تحت السجل.
  const keepKeys = ["contract_number", "project", "subcontractor", "outstanding"];
  const allColumns: DataTableColumn<SubcontractorPayableRow>[] = [
                  {
                    key: "contract_number",
                    header: "العقد",
                    emphasis: "name",
                    render: (row) => row.contract_number,
                    secondary: (row) => row.title,
                  },
                  {
                    key: "project",
                    header: "المشروع",
                    text: true,
                    render: (row) => row.project,
                  },
                  {
                    key: "subcontractor",
                    header: "المقاول",
                    text: true,
                    render: (row) => row.subcontractor,
                  },
                  {
                    key: "status",
                    header: "حالة العقد",
                    width: "9rem",
                    render: (row) => (
                      <StatusBadge tone={statusTone(row.status)} dot>
                        {statusLabel(row.status)}
                      </StatusBadge>
                    ),
                  },
                  {
                    key: "contract_amount",
                    header: "قيمة العقد",
                    numeric: true,
                    render: (row) => fmtMoney(row.contract_amount),
                  },
                  {
                    key: "certified",
                    header: "المعتمد",
                    numeric: true,
                    render: (row) => fmtMoney(row.certified),
                  },
                  {
                    key: "outstanding",
                    header: "المستحق (2000)",
                    numeric: true,
                    render: (row) => fmtMoney(row.outstanding),
                  },
                  {
                    key: "retention_held",
                    header: "المحجوز (2300)",
                    numeric: true,
                    render: (row) => fmtMoney(row.retention_held),
                  },
  ];
  const visibleColumns = allColumns.filter((column) => keepKeys.includes(column.key));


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
              <>
              <WideTableToggle wide={wide} onToggle={toggle} />
              <DataTable
                wrapClassName={wide ? "table-wrap--wide" : undefined}
                renderDetailRow={
                  wide
                    ? undefined
                    : (row) => (
                        <DetailLine
                          items={[
                            ["حالة العقد", statusLabel(row.status)],
                            ["قيمة العقد", fmtMoney(row.contract_amount)],
                            ["المعتمد", fmtMoney(row.certified)],
                            ["المحجوز (2300)", fmtMoney(row.retention_held)],
                          ]}
                        />
                      )
                }
                columns={wide ? allColumns : visibleColumns}
                rows={report.rows}
                rowKey={(row) => row.contract_id}
                searchable={false}
              />
              </>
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
