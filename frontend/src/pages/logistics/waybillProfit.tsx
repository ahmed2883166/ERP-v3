// ربح البوليصة: الرقم المعتمد من الدفتر، وربح المستند «للمقارنة» فقط.
// التقرير قائم في الخادم (/logistics/reports/waybill-profit/) وبلا شاشة؛
// الشاشة تعرض بنود الرد كما هي: إيراد/تكلفة/ربح الدفتر، وربح المستند والفرق،
// والإجماليات، وتطبع ما على الشاشة بنفس الفلتر.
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

const STATUS_LABELS: Record<string, string> = {
  DRAFT: "مسودة",
  CONFIRMED: "مؤكدة",
  IN_TRANSIT: "في الطريق",
  DELIVERED: "تم التسليم",
  INVOICED: "مفوترة",
  SETTLED: "مسوّاة",
  CANCELLED: "ملغاة",
};
const STATUS_TONES: Record<string, BadgeTone> = {
  DRAFT: "grey",
  CONFIRMED: "amber",
  IN_TRANSIT: "amber",
  DELIVERED: "green",
  INVOICED: "green",
  SETTLED: "green",
  CANCELLED: "red",
};

const ROW_COLUMNS: DataTableColumn<Row>[] = [
  {
    key: "number",
    header: "البوليصة",
    emphasis: "name",
    render: (r) => text(r.number),
    secondary: (r) =>
      `${fmtDateDMY(r.pickup_date as string)} · ${text(r.route)}`,
  },
  {
    key: "shipper_name",
    header: "الشركة وصاحب العربية",
    wrap: true,
    render: (r) => (
      <div>
        <div>{text(r.shipper_name)}</div>
        <div className="muted small">{text(r.owner_name)}</div>
      </div>
    ),
  },
  {
    key: "status",
    header: "الحالة",
    render: (r) => (
      <StatusBadge tone={STATUS_TONES[String(r.status)] ?? "grey"}>
        {STATUS_LABELS[String(r.status)] ?? text(r.status)}
      </StatusBadge>
    ),
  },
  {
    key: "ledger_revenue",
    header: "إيراد الدفتر",
    numeric: true,
    render: (r) => (
      <div>
        <div>{money(r.ledger_revenue)}</div>
        {num(r.returns_total) !== 0 ? (
          <div className="muted small">مرتجع {money(r.returns_total)}</div>
        ) : null}
      </div>
    ),
  },
  { key: "ledger_cost", header: "تكلفة الدفتر", numeric: true, render: (r) => money(r.ledger_cost) },
  {
    key: "ledger_profit",
    header: "ربح الدفتر",
    numeric: true,
    render: (r) => (
      <StatusBadge tone={num(r.ledger_profit) < 0 ? "red" : "green"}>{money(r.ledger_profit)}</StatusBadge>
    ),
  },
  {
    key: "document_profit",
    header: "ربح المستند (للمقارنة)",
    numeric: true,
    render: (r) => (
      <div>
        <div>{money(r.document_profit)}</div>
        <div className="muted small">الفرق {money(r.difference)}</div>
      </div>
    ),
  },
];

const TOTAL_COLUMNS: DataTableColumn<Row>[] = [
  { key: "waybills", header: "البوالص", numeric: true, render: (r) => money(r.waybills) },
  { key: "ledger_revenue", header: "إيراد الدفتر", numeric: true, render: (r) => money(r.ledger_revenue) },
  { key: "returns_total", header: "المرتجعات", numeric: true, render: (r) => money(r.returns_total) },
  { key: "ledger_cost", header: "تكلفة الدفتر", numeric: true, render: (r) => money(r.ledger_cost) },
  {
    key: "ledger_profit",
    header: "ربح الدفتر",
    numeric: true,
    render: (r) => (
      <StatusBadge tone={num(r.ledger_profit) < 0 ? "red" : "green"}>{money(r.ledger_profit)}</StatusBadge>
    ),
  },
  { key: "document_profit", header: "ربح المستند", numeric: true, render: (r) => money(r.document_profit) },
  { key: "difference", header: "الفرق", numeric: true, render: (r) => money(r.difference) },
];

export function WaybillProfitPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const query = `company=${companyId ?? 0}${dateFrom ? `&date_from=${dateFrom}` : ""}${
    dateTo ? `&date_to=${dateTo}` : ""
  }`;
  const report = useLoad<Row>(() => apiGet(`/logistics/reports/waybill-profit/?${query}`), [query]);
  const rows = Array.isArray(report.data?.rows) ? (report.data?.rows as Row[]) : [];
  const totals = (report.data?.totals ?? {}) as Row;
  const weightBasis = (report.data?.weight_basis ?? {}) as Row;
  const returnsTotal = rows.reduce((sum, row) => sum + num(row.returns_total), 0);
  const totalsRow: Row = { ...totals, waybills: rows.length, returns_total: returnsTotal };

  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);

  return (
    <div ref={printRef}>
      <PageHeader
        title="ربح البوليصة"
        subtitle="الرقم المعتمد من الدفتر (قيد فاتورة الشركة وقيد إثبات التكلفة)، وربح البوليصة من المستند يظهر «للمقارنة» فقط ولا يدخل الإجمالي المعتمد."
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
          path="/logistics/reports/waybill-profit/"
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
          <Card title="إجمالي الفترة">
            <DataTable
              columns={TOTAL_COLUMNS}
              rows={[totalsRow]}
              rowKey={() => "totals"}
              searchable={false}
              emptyMessage="لا توجد بيانات بعد."
            />
            {report.data?.basis_note ? <p className="muted">{String(report.data.basis_note)}</p> : null}
            {report.data?.policy_note ? <p className="muted">{String(report.data.policy_note)}</p> : null}
            {weightBasis.note ? (
              <p className="muted">
                وزن التوزيع: {money(weightBasis.ledger)} بوليصة من الدفتر، و{money(weightBasis.document)} من
                المستند — {String(weightBasis.note)}
              </p>
            ) : null}
          </Card>

          <Card title="البوالص">
            <DataTable
              columns={ROW_COLUMNS}
              rows={rows}
              rowKey={(row) => String(row.id)}
              tableClassName="table--mobile-cards"
              emptyMessage="لا توجد بوالص في هذه الفترة."
            />
          </Card>
        </>
      )}

      {showPrint ? (
        <TablePrintPreview
          source={printRef}
          docType="logistics_report"
          title="ربح البوليصة"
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
