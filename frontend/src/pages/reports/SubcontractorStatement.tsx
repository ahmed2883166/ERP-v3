// كشف حساب مقاول باطن: حركة ذمّته على المستندات (شهادات معتمدة ودفعات)
// برصيد جاري، ومطابقة رصيد 2000 على الدفتر. المحجوز (2300) قسم منفصل.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  contractingApi,
  fmtMoney,
  type Subcontractor,
  type SubcontractorContract,
} from "../../api";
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

interface StatementRow {
  date: string;
  kind: string;
  kind_ar: string;
  contract_id: number;
  contract: string;
  reference: string;
  description: string;
  debit: string;
  credit: string;
  balance: string;
  gross: string;
  retention: string;
  withholding: string;
  vat: string;
}

interface ContractRow {
  contract_id: number;
  number: string;
  title: string;
  project: string;
  amount: string;
  certified: string;
  paid: string;
  balance: string;
  retention_withheld: string;
  retention_released: string;
  retention_remaining: string;
}

interface SubcontractorStatementData {
  subcontractor_id: number;
  subcontractor_name: string;
  subcontractor_phone: string;
  contract_filter: number | null;
  date_from: string;
  date_to: string;
  count: number;
  opening_balance: string;
  total_certified: string;
  total_paid: string;
  closing_balance: string;
  rows: StatementRow[];
  contracts: ContractRow[];
  retention: { withheld_to_date: string; released_to_date: string; remaining: string };
  reconciliation: {
    documents_balance: string;
    ledger_balance: string;
    difference: string;
    note_ar: string;
  };
  basis_ar: string;
  read_only: boolean;
}

export function SubcontractorStatementPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // الرابط بيوصل من بطاقة مقاول الباطن في «الأطراف»: ?subcontractor=<id>.
  const linkedSub = Number(searchParam("subcontractor") ?? "") || "";
  const [subcontractorId, setSubcontractorId] = useState<number | "">(linkedSub);
  const [contractId, setContractId] = useState<number | "">("");
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState<{
    subcontractor: number | "";
    contract: number | "";
    from: string;
    to: string;
  }>({ subcontractor: linkedSub, contract: "", from: monthStart(), to: today() });

  const subcontractors = useLoad<Subcontractor[]>(
    () => contractingApi.subcontractors.list(companyId ?? 0),
    [companyId],
  );
  const subContracts = useLoad<SubcontractorContract[]>(
    () => contractingApi.subContracts.list(companyId ?? 0),
    [companyId],
  );

  const contractQuery = applied.contract ? `&contract=${applied.contract}` : "";
  const rep = useLoad<SubcontractorStatementData | null>(
    () =>
      applied.subcontractor
        ? apiGet<SubcontractorStatementData>(
            `/reports/subcontractor-statement/?company=${companyId}&subcontractor=${applied.subcontractor}${contractQuery}&date_from=${applied.from}&date_to=${applied.to}`,
          )
        : Promise.resolve(null),
    [companyId, applied.subcontractor, applied.contract, applied.from, applied.to],
  );
  const report = rep.data;

  return (
    <div>
      {!embedded && (

      <PageHeader
        title="كشف حساب مقاول باطن"
        subtitle="الشهادات المعتمدة والدفعات والرصيد الجاري — مطابقًا لرصيد حساب الموردين"
      />
      )}
      <Card title="الفلاتر">
        <div className="form-grid">
          <label className="field">
            <span>مقاول الباطن</span>
            <select
              value={subcontractorId}
              onChange={(event) => {
                setSubcontractorId(event.target.value ? Number(event.target.value) : "");
                setContractId("");
              }}
            >
              <option value="">— اختر المقاول —</option>
              {(subcontractors.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                  {row.phone ? ` — ${row.phone}` : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>العقد (اختياري)</span>
            <select
              value={contractId}
              onChange={(event) => setContractId(event.target.value ? Number(event.target.value) : "")}
              disabled={!subcontractorId}
            >
              <option value="">— كل عقود المقاول —</option>
              {(subContracts.data ?? [])
                .filter((row) => row.subcontractor === subcontractorId)
                .map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.display_number || row.number || row.title}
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
              onClick={() => setApplied({ subcontractor: subcontractorId, contract: contractId, from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="حركة الحساب">
        {applied.subcontractor ? (
          <ReportToolbar
            path="/reports/subcontractor-statement/"
            query={`company=${companyId}&subcontractor=${applied.subcontractor}${contractQuery}&date_from=${applied.from}&date_to=${applied.to}`}
            disabled={!report}
            onPrint={() => setShowPrint(true)}
          />
        ) : null}
        {report?.basis_ar?.trim() ? <div className="notice-box">{report.basis_ar}</div> : null}
        {!applied.subcontractor ? (
          <p className="muted">اختر مقاول الباطن لعرض كشف حسابه.</p>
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
                <span>شهادات الفترة</span>
                <strong>{fmtMoney(report.total_certified)}</strong>
              </div>
              <div className="kpi">
                <span>مدفوعات الفترة</span>
                <strong>{fmtMoney(report.total_paid)}</strong>
              </div>
              <div className="kpi">
                <span>الرصيد الختامي</span>
                <strong>{fmtMoney(report.closing_balance)}</strong>
              </div>
              <div className="kpi">
                <span>محجوز متبقٍ (2300)</span>
                <strong>{fmtMoney(report.retention.remaining)}</strong>
              </div>
            </div>

            {report.rows.length === 0 ? (
              <p className="muted">لا توجد حركة في الفترة.</p>
            ) : (
              <DataTable
                columns={[
                  { key: "date", header: "التاريخ", date: true, render: (row) => fmtDateDMY(row.date) },
                  { key: "kind_ar", header: "المستند", width: "9rem", render: (row) => row.kind_ar },
                  {
                    key: "reference",
                    header: "الرقم",
                    className: "nowrap",
                    width: "7rem",
                    render: (row) => row.reference,
                  },
                  { key: "contract", header: "العقد", width: "8rem", render: (row) => row.contract },
                  { key: "description", header: "البيان", text: true, render: (row) => row.description },
                  { key: "debit", header: "مدين", numeric: true, render: (row) => fmtMoney(row.debit) },
                  { key: "credit", header: "دائن", numeric: true, render: (row) => fmtMoney(row.credit) },
                  { key: "balance", header: "الرصيد", numeric: true, render: (row) => fmtMoney(row.balance) },
                ]}
                rows={report.rows}
                rowKey={(row, index) => `${row.kind}-${row.reference}-${index}`}
                searchable={false}
                footer={[
                  "الإجمالي",
                  null,
                  null,
                  null,
                  `رصيد افتتاحي ${fmtMoney(report.opening_balance)}`,
                  fmtMoney(report.total_paid),
                  fmtMoney(report.total_certified),
                  fmtMoney(report.closing_balance),
                ]}
              />
            )}

            <div className="notice-box">
              {report.reconciliation.note_ar} رصيد المستندات: {fmtMoney(report.reconciliation.documents_balance)} —
              رصيد الدفتر: {fmtMoney(report.reconciliation.ledger_balance)} — الفرق:{" "}
              {fmtMoney(report.reconciliation.difference)}.
            </div>

            {report.contracts.length > 0 && (
              <DataTable
                searchable={false}
                columns={[
                  { key: "title", header: "العقد", text: true, render: (row) => row.title },
                  { key: "project", header: "المشروع", render: (row) => row.project },
                  { key: "amount", header: "قيمة العقد", numeric: true, render: (row) => fmtMoney(row.amount) },
                  { key: "certified", header: "المعتمد", numeric: true, render: (row) => fmtMoney(row.certified) },
                  { key: "paid", header: "المدفوع", numeric: true, render: (row) => fmtMoney(row.paid) },
                  { key: "balance", header: "الرصيد", numeric: true, render: (row) => fmtMoney(row.balance) },
                  {
                    key: "retention_remaining",
                    header: "محجوز متبقٍ",
                    numeric: true,
                    render: (row) => fmtMoney(row.retention_remaining),
                  },
                ]}
                rows={report.contracts}
                rowKey={(row) => row.contract_id}
              />
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="subcontractor_statement"
          title={`كشف حساب مقاول باطن — ${report.subcontractor_name}`}
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note={report.basis_ar}
          sections={[
            {
              columns: ["التاريخ", "المستند", "الرقم", "العقد", "البيان", "مدين", "دائن", "الرصيد"],
              rows: report.rows.map((row) => [
                fmtDateDMY(row.date),
                row.kind_ar,
                row.reference,
                row.contract,
                row.description,
                fmtMoney(row.debit),
                fmtMoney(row.credit),
                fmtMoney(row.balance),
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                "",
                `رصيد افتتاحي ${fmtMoney(report.opening_balance)}`,
                fmtMoney(report.total_paid),
                fmtMoney(report.total_certified),
                fmtMoney(report.closing_balance),
              ],
              numericFrom: 5,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
