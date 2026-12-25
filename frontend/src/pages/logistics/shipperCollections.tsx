// تحصيلات الشاحنين: أعمار وكشف كل شركة مشحون لها، ومطابقة حساب 2120 من
// الدفتر (افتتاحي + مدين − دائن = ختامي) مع تفصيله لكل صاحب عربية.
// الشاشة تقرأ /logistics/reports/shipper-collections/ وتطبع ما عليها بنفس الفلتر.
import { useRef, useState } from "react";
import { apiGet, companyIdOf, fmtMoney } from "../../api";
import { fmtDateDMY } from "../../dates";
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
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { ReportToolbar } from "../../components/ReportToolbar";
import { TablePrintPreview } from "../../components/TablePrint";

type Row = Record<string, unknown>;

/** كل رقم عبر fmtMoney من api.ts؛ والغائب «—» فلا NaN ولا undefined في خلية. */
const money = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : fmtMoney(Number(v)));
const text = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));
const num = (v: unknown) => (v === null || v === undefined || v === "" ? 0 : Number(v));

const BUCKETS: { key: string; label: string }[] = [
  { key: "current", label: "جاري" },
  { key: "1_30", label: "١–٣٠" },
  { key: "31_60", label: "٣١–٦٠" },
  { key: "61_90", label: "٦١–٩٠" },
  { key: "over_90", label: "+٩٠" },
];

const STATE_LABELS: Record<string, string> = { credit: "دائن", debit: "مدين", settled: "مسوّى" };
const STATE_TONES: Record<string, BadgeTone> = { credit: "amber", debit: "red", settled: "green" };
const DOC_LABELS: Record<string, string> = { claim: "مطالبة", settlement: "تسوية" };

const SHIPPER_COLUMNS: DataTableColumn<Row>[] = [
  { key: "shipper_name", header: "الشركة المشحون لها", emphasis: "name", render: (r) => text(r.shipper_name) },
  { key: "billed", header: "مفوتر", numeric: true, render: (r) => money(r.billed) },
  { key: "collected", header: "محصّل", numeric: true, render: (r) => money(r.collected) },
  {
    key: "remaining",
    header: "متبقٍ",
    numeric: true,
    render: (r) => (
      <StatusBadge tone={num(r.remaining) > 0 ? "amber" : "green"}>{money(r.remaining)}</StatusBadge>
    ),
  },
  {
    key: "aging",
    header: "متأخر",
    numeric: true,
    render: (r) => money((r.aging as Row | undefined)?.overdue),
  },
  { key: "unbilled_waybills", header: "بوالص غير مفوترة", numeric: true, render: (r) => money(r.unbilled_waybills) },
  { key: "discount", header: "خصم مسموح", numeric: true, render: (r) => money(r.discount) },
];

const SHIPPER_TOTAL_COLUMNS: DataTableColumn<Row>[] = [
  { key: "shippers", header: "الشاحنون", numeric: true, render: (r) => money(r.shippers) },
  { key: "billed", header: "مفوتر", numeric: true, render: (r) => money(r.billed) },
  { key: "collected", header: "محصّل", numeric: true, render: (r) => money(r.collected) },
  { key: "remaining", header: "متبقٍ", numeric: true, render: (r) => money(r.remaining) },
  { key: "unbilled_waybills", header: "بوالص غير مفوترة", numeric: true, render: (r) => money(r.unbilled_waybills) },
];

const ACCOUNT_COLUMNS: DataTableColumn<Row>[] = [
  { key: "account", header: "الحساب", render: (r) => `${text(r.account)} — ${text(r.account_name)}` },
  { key: "opening_balance", header: "رصيد افتتاحي", numeric: true, render: (r) => money(r.opening_balance) },
  {
    key: "debit",
    header: "مدين الفترة",
    numeric: true,
    render: (r) => money((r.totals as Row | undefined)?.debit),
  },
  {
    key: "credit",
    header: "دائن الفترة",
    numeric: true,
    render: (r) => money((r.totals as Row | undefined)?.credit),
  },
  { key: "closing_balance", header: "رصيد ختامي", numeric: true, render: (r) => money(r.closing_balance) },
  { key: "movement", header: "الحركة", numeric: true, render: (r) => money(r.movement) },
  { key: "trial_balance", header: "رصيد الميزان", numeric: true, render: (r) => money(r.trial_balance) },
  {
    key: "ties",
    header: "المطابقة",
    render: (r) => (
      <StatusBadge tone={r.ties ? "green" : "red"}>{r.ties ? "مطابق للميزان" : "فرق مع الميزان"}</StatusBadge>
    ),
  },
];

const OWNER_COLUMNS: DataTableColumn<Row>[] = [
  { key: "owner_name", header: "صاحب العربية", emphasis: "name", render: (r) => text(r.owner_name) },
  {
    key: "net_2120",
    header: "الرصيد (2120)",
    numeric: true,
    render: (r) => <StatusBadge tone={STATE_TONES[String(r.state)] ?? "grey"}>{money(r.net_2120)}</StatusBadge>,
  },
  {
    key: "state",
    header: "الحالة",
    render: (r) => (
      <StatusBadge tone={STATE_TONES[String(r.state)] ?? "grey"}>
        {STATE_LABELS[String(r.state)] ?? text(r.state)}
      </StatusBadge>
    ),
  },
  ...BUCKETS.map((bucket) => ({
    key: bucket.key,
    header: bucket.label,
    numeric: true,
    render: (r: Row) => money((r.aging as Row | undefined)?.[bucket.key]),
  })),
];

const LINE_COLUMNS: DataTableColumn<Row>[] = [
  { key: "date", header: "التاريخ", date: true, render: (r) => fmtDateDMY(r.date as string) },
  { key: "entry_number", header: "القيد", render: (r) => text(r.entry_number) },
  {
    key: "document_number",
    header: "المستند",
    wrap: true,
    render: (r) =>
      r.document_number ? (
        <div>
          <div>{String(r.document_number)}</div>
          <div className="muted small">
            {DOC_LABELS[String(r.document_type)] ?? text(r.document_type)}
            {r.document_date ? ` — ${fmtDateDMY(r.document_date as string)}` : ""}
          </div>
        </div>
      ) : (
        "غير مُخصَّص"
      ),
  },
  { key: "debit", header: "مدين", numeric: true, render: (r) => money(r.debit) },
  { key: "credit", header: "دائن", numeric: true, render: (r) => money(r.credit) },
  { key: "owner_name", header: "الصاحب", wrap: true, render: (r) => (r.assigned ? text(r.owner_name) : "غير مُخصَّص") },
];

export function ShipperCollectionsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const query = `company=${companyId ?? 0}${dateFrom ? `&date_from=${dateFrom}` : ""}${
    dateTo ? `&date_to=${dateTo}` : ""
  }`;
  const report = useLoad<Row>(() => apiGet(`/logistics/reports/shipper-collections/?${query}`), [query]);
  const shippers = Array.isArray(report.data?.shippers) ? (report.data?.shippers as Row[]) : [];
  const totals = (report.data?.totals ?? {}) as Row;
  const section = (report.data?.claim_liability_2120 ?? {}) as Row;
  const owners = Array.isArray(section.owners) ? (section.owners as Row[]) : [];
  const lines = Array.isArray(section.lines) ? (section.lines as Row[]) : [];
  const unassigned = (section.unassigned ?? {}) as Row;
  const openClaims = (section.open_claims ?? {}) as Row;

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);

  return (
    <div ref={printRef}>
      <PageHeader
        title="تحصيلات الشاحنين"
        subtitle="مفوتر ومحصّل ومتبقٍ لكل شركة مشحون لها على تاريخ الاعتراف (تاريخ قيد فاتورة النقل)، ومطابقة حساب 2120 «مصروفات مستحقة» من الدفتر مع تفصيله لكل صاحب عربية."
      />
      <Card title="فترة التقرير">
        <div className="form-grid">
          <label className="field">
            <span>من</span>
            <DateInput value={dateFrom} onChange={setDateFrom} />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
        </div>
        <ReportToolbar
          path="/logistics/reports/shipper-collections/"
          query={query}
          disabled={!report.data}
          onPrint={() => setShowPrint(true)}
        />
        <div className="form-actions">
          {dateFrom || dateTo ? (
            <Button
              variant="outline-secondary"
              type="button"
              onClick={() => {
                setDateFrom("");
                setDateTo("");
              }}
            >
              كل الفترات
            </Button>
          ) : null}
        </div>
      </Card>

      {report.loading ? (
        <Loading />
      ) : report.error ? (
        <ErrorBox message={report.error} />
      ) : (
        <>
          <Card title="إجمالي الشاحنين">
            <DataTable
              columns={SHIPPER_TOTAL_COLUMNS}
              rows={[{ ...totals, shippers: shippers.length }]}
              rowKey={() => "totals"}
              searchable={false}
              emptyMessage="لا توجد بيانات بعد."
            />
            <p className="muted">
              «متبقٍ» هو الرصيد المفتوح كما في التاريخ (من أعمار الذمم) لا متبقي فواتير الفترة وحدها.
            </p>
          </Card>

          <Card title="الشركات المشحون لها">
            <DataTable
              columns={SHIPPER_COLUMNS}
              rows={shippers}
              rowKey={(row) => String(row.shipper_id)}
              tableClassName="table--mobile-cards"
              emptyMessage="لا توجد شركات لها فواتير أو رصيد في هذه الفترة."
              renderDetailRow={(row) => {
                const aging = (row.aging ?? {}) as Row;
                return (
                  <div className="muted small">
                    {BUCKETS.map((bucket) => `${bucket.label} ${money(aging[bucket.key])}`).join(" · ")} · الإجمالي{" "}
                    {money(aging.total)} · متأخر {money(aging.overdue)}
                  </div>
                );
              }}
            />
          </Card>

          <Card title={`مطابقة حساب ${text(section.account)} — ${text(section.account_name)}`}>
            {report.data?.header ? <p className="muted">{String(report.data.header)}</p> : null}
            <DataTable
              columns={ACCOUNT_COLUMNS}
              rows={[section]}
              rowKey={() => "account"}
              searchable={false}
              emptyMessage="لا توجد بيانات بعد."
            />
            <p className="muted">
              مجموع أرصدة أصحاب العربيات {money(section.owners_total)} + غير مُخصَّص {money(unassigned.amount)} (
              {money(unassigned.lines)} سطر) = رصيد الحساب {money(section.closing_balance)}.
            </p>
            <p className="muted">
              مطالبات مفتوحة على الشاحنين {money(openClaims.amount)} ({money(openClaims.count)} مطالبة) — رصيد الشطب
              المرجعي على 4200 {money(section.write_off_reference)}.
            </p>
          </Card>

          <Card title="أرصدة أصحاب العربيات على 2120">
            <DataTable
              columns={OWNER_COLUMNS}
              rows={owners}
              rowKey={(row) => String(row.owner_id)}
              tableClassName="table--mobile-cards"
              emptyMessage="لا توجد حركة على 2120 في هذه الفترة."
            />
          </Card>

          <Card title="حركة حساب 2120">
            <DataTable
              columns={LINE_COLUMNS}
              rows={lines}
              rowKey={(row, index) => `${String(row.entry_id)}-${index}`}
              tableClassName="table--mobile-cards"
              emptyMessage="لا توجد سطور في هذه الفترة."
            />
            <p className="muted">
              السطر بلا مستند يظهر «غير مُخصَّص» بالرقم ولا يُوزَّع على صاحب — والتفصيل مشتق من مستندات القيود لأن
              الحساب بلا بُعد شريك.
            </p>
          </Card>
        </>
      )}

      {showPrint ? (
        <TablePrintPreview
          source={printRef}
          docType="logistics_report"
          title="تحصيلات الشاحنين"
          meta={[
            { label: "من", value: dateFrom ? fmtDateDMY(dateFrom) : "بداية الفترة" },
            { label: "إلى", value: dateTo ? fmtDateDMY(dateTo) : "كل الفترات" },
          ]}
          onClose={() => setShowPrint(false)}
        />
      ) : null}
    </div>
  );
}
