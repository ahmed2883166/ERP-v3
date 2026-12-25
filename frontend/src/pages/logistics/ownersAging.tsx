// أعمار أصحاب العربيات: رصيد 2120 وشرائحه لكل صاحب، مع بقية أرصدته.
// الأرقام من نفس مصدر شاشة تحصيل الشحّانين (claim_liability_2120) وأرصدة
// أصحاب العربيات من تقارير النقل — الشاشتان تتطابقان على نفس الشركة.
// الشاشة تقرأ /logistics/reports/owners-aging/ وتطبع ما عليها بنفس الفلتر.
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

const STATE_LABELS: Record<string, string> = {
  credit: "دائن",
  debit: "مدين",
  settled: "مسوّى",
};
const STATE_TONES: Record<string, BadgeTone> = {
  credit: "amber",
  debit: "red",
  settled: "green",
};

const BUCKETS: { key: string; label: string }[] = [
  { key: "current", label: "جاري" },
  { key: "1_30", label: "١–٣٠" },
  { key: "31_60", label: "٣١–٦٠" },
  { key: "61_90", label: "٦١–٩٠" },
  { key: "over_90", label: "+٩٠" },
];

const ROW_COLUMNS: DataTableColumn<Row>[] = [
  {
    key: "owner_name",
    header: "صاحب العربية",
    emphasis: "name",
    render: (r) => text(r.owner_name),
    secondary: (r) => {
      const last = r.last_movement as Row | null | undefined;
      if (!last) return "بلا حركة على 2120";
      return `آخر حركة ${fmtDateDMY(last.date as string)}${
        last.entry_number ? ` — قيد ${String(last.entry_number)}` : ""
      }`;
    },
  },
  {
    key: "balance",
    header: "الرصيد (2120)",
    numeric: true,
    render: (r) => <StatusBadge tone={STATE_TONES[String(r.state)] ?? "grey"}>{money(r.balance)}</StatusBadge>,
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
  { key: "overdue", header: "متأخر", numeric: true, render: (r) => money(r.overdue) },
];

const TOTAL_COLUMNS: DataTableColumn<Row>[] = [
  { key: "owners", header: "الأصحاب", numeric: true, render: (r) => money(r.owners) },
  { key: "balance", header: "الرصيد (2120)", numeric: true, render: (r) => money(r.balance) },
  ...BUCKETS.map((bucket) => ({
    key: bucket.key,
    header: bucket.label,
    numeric: true,
    render: (r: Row) => money((r.aging as Row | undefined)?.[bucket.key]),
  })),
  { key: "overdue", header: "متأخر", numeric: true, render: (r) => money(r.overdue) },
];

export function OwnersAgingPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const query = `company=${companyId ?? 0}${dateFrom ? `&date_from=${dateFrom}` : ""}${
    dateTo ? `&date_to=${dateTo}` : ""
  }`;
  const report = useLoad<Row>(() => apiGet(`/logistics/reports/owners-aging/?${query}`), [query]);
  const rows = Array.isArray(report.data?.rows) ? (report.data?.rows as Row[]) : [];
  const totals = (report.data?.totals ?? {}) as Row;

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);

  return (
    <div ref={printRef}>
      <PageHeader
        title="أعمار أصحاب العربيات"
        subtitle="رصيد حساب 2120 لكل صاحب مقسّمًا على شرائح العمر (مدين التسويات يستهلك أقدم دائن أولًا)، مع تأمينه ومطالباته وعهده ودفعاته المقدمة."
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
          path="/logistics/reports/owners-aging/"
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
          <Card title="إجمالي الأصحاب">
            <DataTable
              columns={TOTAL_COLUMNS}
              rows={[totals]}
              rowKey={() => "totals"}
              searchable={false}
              emptyMessage="لا توجد بيانات بعد."
            />
            <p className="muted">
              أصحاب عليهم رصيد مدين: {money(totals.debit_owners)} — أصحاب لهم رصيد: {money(totals.credit_owners)}.
              تأمين/ادخار {money(totals.insurance)} · مطالبات {money(totals.claims)} · عهد {money(totals.custody)} ·
              دفعات مقدمة {money(totals.advances)}.
            </p>
            <p className="muted">
              الرصيد والشرائح من نفس مصدر شاشة «تحصيلات الشاحنين» (حساب 2120 من الدفتر)، وبقية الأرصدة من تقارير
              النقل — الشاشتان تتطابقان على نفس الشركة.
            </p>
          </Card>

          <Card title="أصحاب العربيات">
            <DataTable
              columns={ROW_COLUMNS}
              rows={rows}
              rowKey={(row) => String(row.owner_id)}
              tableClassName="table--mobile-cards"
              emptyMessage="لا يوجد أصحاب عربيات لهم حركة أو رصيد."
              renderDetailRow={(row) => {
                const last = row.last_movement as Row | null | undefined;
                return (
                  <div className="muted small">
                    تأمين/ادخار {money(row.insurance)} · مطالبات {money(row.claims)} · عهد {money(row.custody)} ·
                    دفعات مقدمة {money(row.advances)}
                    {last ? (
                      <>
                        {" "}
                        · آخر حركة {fmtDateDMY(last.date as string)}
                        {last.entry_number ? ` (قيد ${String(last.entry_number)})` : ""}
                        {last.document ? ` — مستند ${String(last.document)}` : ""}
                      </>
                    ) : (
                      <> · بلا حركة على 2120</>
                    )}
                    {row.state_note ? <> · {String(row.state_note)}</> : null}
                  </div>
                );
              }}
            />
            <p className="muted">
              الشرائح على الرصيد المفتوح: كل دائن على 2120 يُعمَّر بتاريخ مستنده، ومدين التسويات يستهلك أقدم دائن
              أولًا؛ «متأخر» = مجموع ما تجاوز ٣٠ يومًا.
            </p>
          </Card>
        </>
      )}

      {showPrint ? (
        <TablePrintPreview
          source={printRef}
          docType="logistics_report"
          title="أعمار أصحاب العربيات"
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
