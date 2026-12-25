// مراجعة قيود إعادة تصنيف فروق العملة القديمة بلا رابط مستند.
// قراءة فقط؛ العكس يدوي من اليومية بعد مراجعة المستند الأصلي.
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
import { fmtPeriodArLong } from "../../datesAr";
import { fmtDateDMY } from "../../dates";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface FxReclassReviewRow {
  entry_id: number;
  number: string;
  entry_date: string;
  description: string;
  status: string;
  counts_in_balances: boolean;
  unrealized_side: string;
  realized_side: string;
  note: string;
}

interface FxReclassReviewData {
  date_from: string;
  date_to: string;
  count: number;
  total_unrealized_side: string;
  rows: FxReclassReviewRow[];
  read_only: boolean;
}

function statusTone(status: string): BadgeTone {
  switch (status) {
    case "POSTED":
      return "green";
    case "DRAFT":
      return "amber";
    case "REVERSED":
      return "red";
    default:
      return "grey";
  }
}

function statusLabel(status: string): string {
  switch (status) {
    case "POSTED":
      return "مرحّل";
    case "DRAFT":
      return "مسودة";
    case "REVERSED":
      return "معكوس";
    default:
      return status;
  }
}

export function FxReclassReviewPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
  });

  const rep = useLoad<FxReclassReviewData>(
    () =>
      apiGet<FxReclassReviewData>(
        `/reports/fx-reclass-review/?company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to],
  );
  const report = rep.data;
  // الجمع بالقروش: إجمالي عمود مالي لا يُحسب بعوامات ثم يُقرَّب.
  const totalRealizedSide = report
    ? (
        report.rows.reduce(
          (cents, row) => cents + Math.round(Number(row.realized_side) * 100),
          0,
        ) / 100
      ).toFixed(2)
    : "0.00";
  // نفس الأعمدة الثمانية وبنفس الترتيب، عبر الجدول الموحّد DataTable.
  const { wide, toggle } = useWideTable();
  const allColumns: DataTableColumn<FxReclassReviewRow>[] = [
    {
      key: "number",
      header: "الرقم",
      className: "nowrap",
      width: "6.5rem",
      render: (row) => row.number,
    },
    {
      key: "entry_date",
      header: "التاريخ",
      date: true,
      render: (row) => fmtDateDMY(row.entry_date),
    },
    { key: "description", header: "البيان", text: true, render: (row) => row.description },
    {
      key: "status",
      header: "الحالة",
      width: "9rem",
      render: (row) => (
        <StatusBadge tone={statusTone(row.status)} dot>
          {statusLabel(row.status)}
        </StatusBadge>
      ),
    },
    {
      key: "counts_in_balances",
      header: "في الميزان؟",
      width: "6rem",
      render: (row) => (row.counts_in_balances ? "نعم" : "لا"),
    },
    {
      key: "unrealized_side",
      header: "جانب 4720/5720",
      numeric: true,
      render: (row) => fmtMoney(row.unrealized_side),
    },
    {
      key: "realized_side",
      header: "جانب 4710/5710",
      numeric: true,
      render: (row) => fmtMoney(row.realized_side),
    },
    { key: "note", header: "ملاحظة", text: true, render: (row) => row.note },
  ];
  // القاعدة: «مين / إمتى / كام» على الشاشة، والوسطاء في سطر تحت السجل.
  const columns = allColumns.filter((column) =>
    ["number", "entry_date", "description", "status"].includes(column.key),
  );

  return (
    <div>
      <PageHeader
        title="مراجعة قيود إعادة تصنيف فروق العملة"
        subtitle="قيود قديمة بلا رابط مستند — قراءة فقط، العكس يدوي من اليومية"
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
            <Button
              variant="primary"
              type="button"
              onClick={() => setApplied({ from: dateFrom, to: dateTo })}
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      <Card title="القيود المطلوب مراجعتها">
        <ReportToolbar
          path="/reports/fx-reclass-review/"
          query={`company=${companyId}&date_from=${applied.from}&date_to=${applied.to}`}
          disabled={!report}
          onPrint={() => setShowPrint(true)}
        />
        <div className="notice-box">
          العكس يدوي — النظام لا ينشئ قيد عكس تلقائيًا لهذه القيود، ويُراجع
          المستند الأصلي قبل أي عكس من اليومية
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
                <span>عدد القيود</span>
                <strong>{report.count}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي جانب 4720/5720</span>
                <strong>{fmtMoney(report.total_unrealized_side)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي جانب 4710/5710</span>
                <strong>{fmtMoney(totalRealizedSide)}</strong>
              </div>
            </div>
            {report.rows.length === 0 ? (
              <p className="muted">لا قيود إعادة تصنيف في هذه الفترة.</p>
            ) : (
              <>
                <WideTableToggle wide={wide} onToggle={toggle} />
                <DataTable
                  columns={wide ? allColumns : columns}
                  rows={report.rows}
                  rowKey={(row) => row.entry_id}
                  searchable={false}
                  wrapClassName={wide ? "table-wrap--wide" : undefined}
                  renderDetailRow={
                    wide
                      ? undefined
                      : (row) => (
                          <DetailLine
                            items={[
                              ["في الميزان؟", row.counts_in_balances ? "نعم" : "لا"],
                              ["جانب 4720/5720", fmtMoney(row.unrealized_side)],
                              ["جانب 4710/5710", fmtMoney(row.realized_side)],
                              ["ملاحظة", row.note || "—"],
                            ]}
                          />
                        )
                  }
                />
              </>
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <ReportPrint
          docType="fx_reclass_review"
          title="مراجعة قيود إعادة تصنيف فروق العملة"
          period={fmtPeriodArLong(report.date_from, report.date_to)}
          note="العكس يدوي — النظام لا ينشئ قيد عكس تلقائيًا لهذه القيود"
          sections={[
            {
              columns: [
                "الرقم",
                "التاريخ",
                "البيان",
                "الحالة",
                "في الميزان؟",
                "جانب 4720/5720",
                "جانب 4710/5710",
                "ملاحظة",
              ],
              rows: report.rows.map((row) => [
                row.number,
                fmtDateDMY(row.entry_date),
                row.description,
                statusLabel(row.status),
                row.counts_in_balances ? "نعم" : "لا",
                fmtMoney(row.unrealized_side),
                fmtMoney(row.realized_side),
                row.note,
              ]),
              totalRow: [
                "الإجمالي",
                "",
                "",
                "",
                "",
                fmtMoney(report.total_unrealized_side),
                fmtMoney(totalRealizedSide),
                "",
              ],
            },
          ]}
          onClose={() => setShowPrint(false)}
        />
      )}
    </div>
  );
}
