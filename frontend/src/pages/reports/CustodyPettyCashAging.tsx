// أعمار العهد والنثريات: عهد الموظفين (1160) وصناديق النثريات (1020) بشرائح
// أعمارهما، ثم سطر تسوية لكل حساب رقابي. عمر العهدة من تاريخ صرفها، ورصيد
// الصندوق من تاريخ آخر تمويل أو إعادة تعبئة. الفرق يُعرض ولا يُسوّى.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, type DataTableColumn } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateDMY } from "../../dates";
import { fmtDateArLong } from "../../datesAr";
import { today } from "../commercial";

interface Settlement {
  account_code: string;
  account_name: string;
  direction: string;
  subledger_total: string;
  unallocated: string;
  ledger_balance: string;
  basis: string;
  note: string;
  reconciled: boolean;
}

interface CustodyRow {
  side: "custody";
  document: number;
  employee_code: string;
  employee_name: string;
  purpose: string;
  treasury: string;
  document_date: string;
  days: number;
  amount: string;
  settled: string;
  bucket_label: string;
  total: string;
}

interface PettyRow {
  side: "petty_cash";
  document: number;
  code: string;
  name: string;
  custodian_name: string;
  approved_amount: string;
  balance: string;
  consumed: string;
  document_date: string;
  days: number;
  bucket_label: string;
  total: string;
}

interface Side {
  key: "custody" | "petty_cash";
  title: string;
  account_code: string;
  account_name: string;
  rows: Array<CustodyRow | PettyRow>;
  total: string;
  count: number;
  settlement: Settlement;
}

interface CustodyPettyData {
  as_of: string;
  sides: Side[];
  settlement: Settlement[];
  totals: { custody: string; petty_cash: string; all: string };
  count: number;
  unallocated_total: string;
  custody_open_count: number | null;
}

const custodyColumns: DataTableColumn<CustodyRow>[] = [
  {
    key: "employee_name",
    header: "الموظف",
    text: true,
    render: (row) => (
      <>
        {row.employee_name}
        <span className="cell-sub">
          {row.employee_code}
          {row.treasury ? ` — ${row.treasury}` : ""}
        </span>
      </>
    ),
  },
  { key: "purpose", header: "الغرض", render: (row) => row.purpose || "—" },
  { key: "document_date", header: "تاريخ الصرف", className: "nowrap", width: "7rem", render: (row) => fmtDateDMY(row.document_date) },
  { key: "days", header: "العمر", numeric: true, width: "5rem", render: (row) => `${row.days}` },
  { key: "amount", header: "المبلغ", numeric: true, render: (row) => fmtMoney(row.amount) },
  { key: "settled", header: "المسوَّى", numeric: true, render: (row) => fmtMoney(row.settled) },
  { key: "total", header: "المتبقي", numeric: true, render: (row) => fmtMoney(row.total) },
  { key: "bucket_label", header: "الشريحة", className: "nowrap", render: (row) => row.bucket_label },
];

const pettyColumns: DataTableColumn<PettyRow>[] = [
  {
    key: "name",
    header: "الصندوق",
    text: true,
    render: (row) => (
      <>
        {row.name}
        <span className="cell-sub">{row.code}</span>
      </>
    ),
  },
  { key: "custodian_name", header: "أمين الصندوق", render: (row) => row.custodian_name || "—" },
  { key: "document_date", header: "آخر تمويل", className: "nowrap", width: "7rem", render: (row) => fmtDateDMY(row.document_date) },
  { key: "days", header: "العمر", numeric: true, width: "5rem", render: (row) => `${row.days}` },
  { key: "approved_amount", header: "المعتمد", numeric: true, render: (row) => fmtMoney(row.approved_amount) },
  { key: "consumed", header: "المستهلك", numeric: true, render: (row) => fmtMoney(row.consumed) },
  { key: "total", header: "الرصيد القائم", numeric: true, render: (row) => fmtMoney(row.total) },
  { key: "bucket_label", header: "الشريحة", className: "nowrap", render: (row) => row.bucket_label },
];

interface SettlementLine {
  label: string;
  amount: string;
  note: string;
}

function SettlementTable({ settlement }: { settlement: Settlement }) {
  const lines: SettlementLine[] = [
    { label: "صافي الدفتري الفرعي (الأعمار)", amount: fmtMoney(settlement.subledger_total), note: settlement.basis },
    {
      label: "غير مُوزَّع",
      amount: fmtMoney(settlement.unallocated),
      note: settlement.reconciled ? "مطابق — لا فرق" : "الفرق معروض ولا يُسوّى",
    },
    {
      label: `رصيد حساب ${settlement.account_code} في الدفتر`,
      amount: fmtMoney(settlement.ledger_balance),
      note: settlement.note,
    },
  ];
  const columns: DataTableColumn<SettlementLine>[] = [
    { key: "label", header: "البيان", text: true, render: (row) => row.label },
    { key: "amount", header: "المبلغ", numeric: true, width: "9rem", render: (row) => row.amount },
    { key: "note", header: "الأساس", render: (row) => row.note },
  ];
  return (
    <DataTable
      columns={columns}
      rows={lines}
      rowKey={(row) => row.label}
      searchable={false}
      dense
      caption={`تسوية الحساب الرقابي ${settlement.account_code} — ${settlement.account_name}`}
    />
  );
}

export function CustodyPettyCashAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState(today());

  const query = `company=${companyId}&as_of=${applied}`;
  const rep = useLoad<CustodyPettyData>(
    () => apiGet<CustodyPettyData>(`/reports/custody-petty-cash-aging/?${query}`),
    [companyId, applied],
  );
  const report = rep.data;
  const custody = report?.sides.find((side) => side.key === "custody");
  const petty = report?.sides.find((side) => side.key === "petty_cash");
  const custodyRows = (custody?.rows ?? []) as CustodyRow[];
  const pettyRows = (petty?.rows ?? []) as PettyRow[];

  return (
    <div>
      <PageHeader
        title="أعمار العهد والنثريات"
        subtitle="عهد الموظفين (1160) وصناديق النثريات (1020): العمر والرصيد القائم، وسطر تسوية لكل حساب"
      />
      <Card title="تاريخ التقرير">
        <div className="form-grid">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الإجمالي">
        <ReportToolbar
          path="/reports/custody-petty-cash-aging/"
          query={query}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        {report && (
          <div className="kpi-row">
            <div className="kpi">
              <span>العهد (1160)</span>
              <strong>{fmtMoney(report.totals.custody)}</strong>
            </div>
            <div className="kpi">
              <span>النثريات (1020)</span>
              <strong>{fmtMoney(report.totals.petty_cash)}</strong>
            </div>
            <div className="kpi">
              <span>الإجمالي</span>
              <strong>{fmtMoney(report.totals.all)}</strong>
            </div>
            <div className="kpi">
              <span>غير مُوزَّع (الحسابان)</span>
              <strong>{fmtMoney(report.unallocated_total)}</strong>
            </div>
          </div>
        )}
      </Card>
      {rep.loading ? (
        <Loading />
      ) : rep.error ? (
        <ErrorBox message={rep.error} />
      ) : !report ? (
        <EmptyState title="لا توجد بيانات." />
      ) : (
        <>
          <Card title={`${custody?.title ?? "العهد"} — حساب ${custody?.account_code ?? "1160"}`}>
            {custodyRows.length === 0 ? (
              <EmptyState title="لا توجد عهد قائمة." />
            ) : (
              <DataTable
                columns={custodyColumns}
                rows={custodyRows}
                rowKey={(row) => `custody-${row.document}`}
                searchable={false}
                footer={["الإجمالي", null, null, null, null, null, fmtMoney(custody?.total ?? "0"), null]}
              />
            )}
            {custody && <SettlementTable settlement={custody.settlement} />}
          </Card>
          <Card title={`${petty?.title ?? "النثريات"} — حساب ${petty?.account_code ?? "1020"}`}>
            {pettyRows.length === 0 ? (
              <EmptyState title="لا توجد صناديق نثريات." />
            ) : (
              <DataTable
                columns={pettyColumns}
                rows={pettyRows}
                rowKey={(row) => `petty-${row.document}`}
                searchable={false}
                footer={["الإجمالي", null, null, null, null, null, fmtMoney(petty?.total ?? "0"), null]}
              />
            )}
            {petty && <SettlementTable settlement={petty.settlement} />}
          </Card>
        </>
      )}
      {showPrint && report && (
        <ReportPrint
          docType="custody_petty_cash_aging"
          title="أعمار العهد والنثريات"
          period={`في تاريخ ${fmtDateArLong(report.as_of)}`}
          note="العهدة تُعمَّر من تاريخ صرفها، ورصيد الصندوق من تاريخ آخر تمويل أو إعادة تعبئة. الفرق يُعرض ولا يُسوّى."
          sections={[
            {
              title: `العهد — حساب ${custody?.account_code ?? "1160"}`,
              columns: ["الموظف", "الكود", "الغرض", "تاريخ الصرف", "العمر", "المبلغ", "المسوَّى", "المتبقي", "الشريحة"],
              rows: custodyRows.map((row) => [
                row.employee_name,
                row.employee_code,
                row.purpose || "—",
                fmtDateDMY(row.document_date),
                `${row.days}`,
                fmtMoney(row.amount),
                fmtMoney(row.settled),
                fmtMoney(row.total),
                row.bucket_label,
              ]),
              totalRow: ["الإجمالي", "", "", "", "", "", "", fmtMoney(custody?.total ?? "0"), ""],
              numericFrom: 5,
            },
            {
              title: `النثريات — حساب ${petty?.account_code ?? "1020"}`,
              columns: ["الصندوق", "الكود", "أمين الصندوق", "آخر تمويل", "العمر", "المعتمد", "المستهلك", "الرصيد", "الشريحة"],
              rows: pettyRows.map((row) => [
                row.name,
                row.code,
                row.custodian_name || "—",
                fmtDateDMY(row.document_date),
                `${row.days}`,
                fmtMoney(row.approved_amount),
                fmtMoney(row.consumed),
                fmtMoney(row.total),
                row.bucket_label,
              ]),
              totalRow: ["الإجمالي", "", "", "", "", "", "", fmtMoney(petty?.total ?? "0"), ""],
              numericFrom: 5,
            },
            {
              title: "تسوية الحسابين الرقابيين",
              columns: ["الحساب", "صافي الأعمار", "غير مُوزَّع", "رصيد الدفتر", "الأساس"],
              rows: (report.settlement ?? []).map((item) => [
                `${item.account_code} — ${item.account_name}`,
                fmtMoney(item.subledger_total),
                fmtMoney(item.unallocated),
                fmtMoney(item.ledger_balance),
                item.basis,
              ]),
              numericFrom: 1,
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
