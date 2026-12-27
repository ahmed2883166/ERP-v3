// الأعمار الموحدة: العملاء والموردون في تقرير واحد، وكل جانب يُغلق بسطر
// تسوية بين الدفتري الفرعي ورصيد الحساب الرقابي (1100/2000). الفرق يُعرض
// ولا يُسوّى — قرار معتمد. كل رقم من الخادم: لا جمع ولا حساب هنا.
import { useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { useAuth } from "../../auth";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, type DataTableColumn } from "../../components/ui";
import { ReportPrint } from "../../components/ReportPrint";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { fmtDateArLong } from "../../datesAr";
import { today } from "../commercial";

const BUCKETS = [
  { key: "current", label: "غير مستحقة" },
  { key: "1_30", label: "1–30" },
  { key: "31_60", label: "31–60" },
  { key: "61_90", label: "61–90" },
  { key: "over_90", label: "+90" },
];

interface AgingRow {
  partner_id: number | null;
  partner_name: string;
  current: string;
  "1_30": string;
  "31_60": string;
  "61_90": string;
  over_90: string;
  total: string;
  advances: string;
  net_total: string;
  overdue: string;
  /** صف صفري صريح (مورد له حركة حتى التاريخ ورصيده صفر) — include_zero. */
  zero_balance?: boolean;
}

interface Settlement {
  account_code: string;
  direction: string;
  rows_total: string;
  subledger_total: string;
  unallocated: string;
  ledger_balance: string;
  ledger_debit_balance: string;
  basis: string;
  note: string;
  reconciled: boolean;
}

interface AgingSide {
  key: "ar" | "ap";
  title: string;
  account_code: string;
  rows: AgingRow[];
  buckets: Record<string, string>;
  total: string;
  advances: string;
  net_total: string;
  overdue: string;
  settlement: Settlement;
}

interface UnifiedAgingData {
  as_of: string;
  sides: AgingSide[];
  settlement: Settlement[];
  unallocated_total: string;
  patient_advances_used: string | null;
  subcontractor_2000: string;
  branchless_opening_excluded: string | null;
}

interface SettlementLine {
  label: string;
  amount: string;
  note: string;
}

const bucketValue = (row: AgingRow, key: string): string =>
  (row as unknown as Record<string, string>)[key] ?? "0";

function SettlementTable({ settlement }: { settlement: Settlement }) {
  const lines: SettlementLine[] = [
    { label: "صافي الدفتري الفرعي (الأعمار)", amount: fmtMoney(settlement.subledger_total), note: settlement.basis },
    {
      label: "غير مُوزَّع",
      amount: fmtMoney(settlement.unallocated),
      note: settlement.reconciled ? "مطابق — لا فرق" : "الفرق معروض ولا يُسوّى",
    },
    {
      label: `رصيد حساب ${settlement.account_code} في الدفتر (${settlement.direction})`,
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
      caption={`تسوية الحساب الرقابي ${settlement.account_code}`}
    />
  );
}

function SideBlock({ side }: { side: AgingSide }) {
  const columns: DataTableColumn<AgingRow>[] = [
    {
      key: "partner_name",
      header: side.key === "ar" ? "العميل" : "المورد",
      text: true,
      render: (row) => (
        <>
          {row.partner_name}
          {row.zero_balance ? (
            <span className="cell-sub">رصيد صفر</span>
          ) : (
            <span className="cell-sub">متأخر: {fmtMoney(row.overdue)}</span>
          )}
        </>
      ),
    },
    ...BUCKETS.map((bucket) => ({
      key: bucket.key,
      header: bucket.label,
      numeric: true,
      className: "nowrap",
      render: (row: AgingRow) => fmtMoney(bucketValue(row, bucket.key)),
    })),
    { key: "advances", header: "مقدم/فائض", numeric: true, render: (row) => fmtMoney(row.advances) },
    { key: "total", header: "الإجمالي", numeric: true, render: (row) => fmtMoney(row.total) },
    { key: "net_total", header: "الصافي", numeric: true, render: (row) => fmtMoney(row.net_total) },
  ];

  const footer = [
    "الإجمالي",
    ...BUCKETS.map((bucket) => fmtMoney(side.buckets?.[bucket.key] ?? "0")),
    fmtMoney(side.advances),
    fmtMoney(side.total),
    fmtMoney(side.net_total),
  ];

  return (
    <Card title={`${side.title} — حساب ${side.account_code}`}>
      <div className="kpi-row">
        <div className="kpi">
          <span>الإجمالي</span>
          <strong>{fmtMoney(side.total)}</strong>
        </div>
        <div className="kpi">
          <span>المقدمات / فائض السداد</span>
          <strong>{fmtMoney(side.advances)}</strong>
        </div>
        <div className="kpi">
          <span>الصافي</span>
          <strong>{fmtMoney(side.net_total)}</strong>
        </div>
        <div className="kpi">
          <span>المتأخر</span>
          <strong>{fmtMoney(side.overdue)}</strong>
        </div>
      </div>
      {side.rows.length === 0 ? (
        <EmptyState title="لا توجد أرصدة." />
      ) : (
        <DataTable columns={columns} rows={side.rows} rowKey={(row) => `${side.key}-${row.partner_id}-${row.partner_name}`} searchable={false} footer={footer} />
      )}
      <SettlementTable settlement={side.settlement} />
    </Card>
  );
}

export function UnifiedAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [asOf, setAsOf] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState(today());
  // فلتر الأرصدة الصفرية: كان في شاشة أعمار الذمم الدائنة قبل دمجها هنا
  // (٢٧/١٢). يُطبَّق على الخادم (include_zero) لا في المتصفح.
  const [showZero, setShowZero] = useState(false);

  const query = `company=${companyId}&as_of=${applied}${showZero ? "&include_zero=1" : ""}`;
  const rep = useLoad<UnifiedAgingData>(
    () => apiGet<UnifiedAgingData>(`/reports/unified-aging/?${query}`),
    [companyId, applied, showZero],
  );
  const report = rep.data;
  const sides = report?.sides ?? [];

  return (
    <div>
      <PageHeader
        title="أعمار موحدة — عملاء وموردون"
        subtitle="كل جانب بشرائحه، ثم سطر تسوية يربط الدفتري الفرعي برصيد الحساب الرقابي 1100/2000"
      />
      <Card title="تاريخ التقرير">
        <div className="form-grid">
          <label className="field">
            <span>في تاريخ</span>
            <DateInput value={asOf} onChange={setAsOf} />
          </label>
          <label className="field field-check">
            <input
              type="checkbox"
              checked={showZero}
              onChange={(event) => setShowZero(event.target.checked)}
              aria-label="إظهار الأرصدة الصفرية"
            />
            <span>إظهار الأرصدة الصفرية</span>
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" onClick={() => setApplied(asOf)}>
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="الإجمالي">
        <ReportToolbar path="/reports/unified-aging/" query={query} disabled={!report} onPrint={() => setShowPrint(true)} />
        {report && (
          <div className="kpi-row">
            <div className="kpi">
              <span>إجمالي غير المُوزَّع (الجانبان)</span>
              <strong>{fmtMoney(report.unallocated_total)}</strong>
            </div>
            <div className="kpi">
              <span>مستحق مقاولي الباطن (2000)</span>
              <strong>{fmtMoney(report.subcontractor_2000)}</strong>
            </div>
            {report.patient_advances_used != null && (
              <div className="kpi">
                <span>فائض سداد المرضى المستخدم</span>
                <strong>{fmtMoney(report.patient_advances_used)}</strong>
              </div>
            )}
          </div>
        )}
        {report?.branchless_opening_excluded && (
          <div className="notice-box">{report.branchless_opening_excluded}</div>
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
          {sides.map((side) => (
            <SideBlock key={side.key} side={side} />
          ))}
        </>
      )}
      {showPrint && report && (
        <ReportPrint
          docType="unified_aging"
          title="أعمار موحدة — عملاء وموردون"
          period={`في تاريخ ${fmtDateArLong(report.as_of)}`}
          note="الفرق في سطر التسوية يُعرض ولا يُسوّى: ذمة بلا مستند أو ذمة نشاط آخر."
          sections={[
            ...sides.map((side) => ({
              title: `${side.title} — حساب ${side.account_code}`,
              columns: [side.key === "ar" ? "العميل" : "المورد", ...BUCKETS.map((b) => b.label), "مقدم/فائض", "الإجمالي", "الصافي"],
              rows: side.rows.map((row) => [
                row.partner_name,
                ...BUCKETS.map((b) => fmtMoney(bucketValue(row, b.key))),
                fmtMoney(row.advances),
                fmtMoney(row.total),
                fmtMoney(row.net_total),
              ]),
              totalRow: [
                "الإجمالي",
                ...BUCKETS.map((b) => fmtMoney(side.buckets?.[b.key] ?? "0")),
                fmtMoney(side.advances),
                fmtMoney(side.total),
                fmtMoney(side.net_total),
              ],
              numericFrom: 1,
            })),
            {
              title: "تسوية الحسابات الرقابية",
              columns: ["الحساب", "صافي الأعمار", "غير مُوزَّع", "رصيد الدفتر", "الأساس"],
              rows: (report.settlement ?? []).map((item) => [
                item.account_code,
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
