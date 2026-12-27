// دفتر الأستاذ المساعد — كشف حساب عميل أو مورّد: رصيد افتتاحي +
// حركات المستندات (فواتير آجلة، مرتجعات، إيصالات/مدفوعات) برصيد متحرك.
// فواتير النقد/البنك لا تمسّ الذمم فلا تظهر هنا.
import { useState } from "react";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type Partner,
} from "../../api";
import { useAuth } from "../../auth";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { ReportEmpty } from "../../components/ReportEmpty";
import { PrintPreview } from "../../components/PrintPreview";
import { today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { fmtDateDMY } from "../../dates";
import { docTypeAr } from "../../labels";
import { DateInput } from "../../components/DateInput";

import { fmtPeriodArLong } from "../../datesAr";
import { Button } from "../../components/Button";
function StatementTable({ lines }: { lines: StatementLine[] }) {
  return (
    <div className="table-wrap">
    <table>
      <thead>
        <tr>
          <th>التاريخ</th>
          <th>المستند</th>
          <th>الرقم</th>
          <th>مدين</th>
          <th>دائن</th>
          <th>الرصيد</th>
        </tr>
      </thead>
      <tbody>
        {lines.map((line, i) => (
          <tr key={`${line.date}-${line.number}-${i}`}>
            <td className="nowrap">{fmtDateDMY(line.date)}</td>
            <td>{docTypeAr(line.doc_type)}</td>
            <td>{line.number}</td>
            <td className="num">{fmtMoney(line.debit)}</td>
            <td className="num">{fmtMoney(line.credit)}</td>
            <td>
              <strong>{fmtMoney(line.balance)}</strong>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  );
}

interface StatementLine {
  date: string;
  doc_type: string;
  number: string;
  debit: string;
  credit: string;
  balance: string;
}

interface PartnerStatementData {
  company: number;
  partner_type: string;
  partner_id: number;
  partner_name: string;
  date_from: string;
  date_to: string;
  opening_balance: string;
  lines: StatementLine[];
  totals: { debit: string; credit: string };
  closing_balance: string;
  advance_opening_balance?: string;
  advance_lines?: { date: string; doc_type: string; number: string; amount: string; balance: string }[];
  advance_closing_balance?: string;
  /** ملخص يمنع الالتباس: المستحق في الذمم + الدفعات المقدمة + الصافي. */
  summary?: {
    due: string;
    advance: string;
    net: string;
    due_label: string;
    advance_label: string;
  };
}

export function PartnerStatementPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // «كل الحركات» افتراضيًا: بلا تاريخ بداية يبدأ الكشف من أول حركة للطرف.
  // الافتراضي القديم (أول الشهر) كان يخفي كل حركة أقدم فيبدو الكشف فاضيًا
  // ورصيده غير صفر. المستخدم يضيّق الفترة بنفسه لو أراد.
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState(today());
  const [showPrint, setShowPrint] = useState(false);
  const [partnerType, setPartnerType] = useState<"customer" | "supplier">(
    "customer",
  );
  const [partnerId, setPartnerId] = useState("");
  const [applied, setApplied] = useState<{
    from: string;
    to: string;
    type: "customer" | "supplier";
    partner: string;
  }>({ from: "", to: today(), type: "customer", partner: "" });

  const partners = useLoad<Partner[]>(
    () =>
      apiGet<Partner[]>(
        `/partners/${partnerType === "customer" ? "customers" : "suppliers"}/?company=${companyId}`,
      ),
    [companyId, partnerType],
  );
  const rep = useLoad<PartnerStatementData | null>(
    () =>
      applied.partner
        ? apiGet<PartnerStatementData>(
            `/reports/partner-statement/?company=${companyId}&partner_type=${applied.type}&partner=${applied.partner}&date_to=${applied.to}` +
              (applied.from ? `&date_from=${applied.from}` : ""),
          )
        : Promise.resolve(null),
    [companyId, applied.from, applied.to, applied.type, applied.partner],
  );
  const report = rep.data;

  return (
    <div>
      {!embedded && (

      <PageHeader
        title="كشف حساب عميل/مورد"
        subtitle="دفتر الأستاذ المساعد — رصيد افتتاحي + حركات برصيد متحرك"
      />
      )}
      <Card title="الشريك والفترة">
        <div className="form-grid-inline">
          <label className="field">
            <span>النوع</span>
            <select
              value={partnerType}
              onChange={(e) => {
                const t = e.target.value as "customer" | "supplier";
                setPartnerType(t);
                setPartnerId("");
              }}
            >
              <option value="customer">عميل</option>
              <option value="supplier">مورّد</option>
            </select>
          </label>
          <label className="field">
            <span>{partnerType === "customer" ? "العميل *" : "المورّد *"}</span>
            <select
              value={partnerId}
              onChange={(e) => setPartnerId(e.target.value)}
            >
              <option value="">— اختر —</option>
              {(partners.data ?? []).map((p) => (
                <option key={p.id} value={String(p.id)}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>من (فاضي = كل الحركات)</span>
            <DateInput value={dateFrom} onChange={setDateFrom} placeholder="من أول حركة" />
          </label>
          <label className="field">
            <span>إلى</span>
            <DateInput value={dateTo} onChange={setDateTo} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="button" disabled={!partnerId} onClick={() =>
                setApplied({
                  from: dateFrom,
                  to: dateTo,
                  type: partnerType,
                  partner: partnerId,
                })
              }
            >
              عرض
            </Button>
          </div>
        </div>
      </Card>
      {!applied.partner ? (
        <p className="muted">اختر شريكًا لعرض كشف حسابه.</p>
      ) : (
        <Card title="الحركات">
          <ReportToolbar
            path="/reports/partner-statement/"
            query={
              `company=${companyId}&partner_type=${applied.type}&partner=${applied.partner}&date_to=${applied.to}` +
              (applied.from ? `&date_from=${applied.from}` : "")
            }
            disabled={!report}
            onPrint={() => setShowPrint(true)}
          />
          {rep.loading ? (
            <Loading />
          ) : rep.error ? (
            <ErrorBox message={rep.error} />
          ) : !report ? (
            <p className="muted empty-hint">
              اختر الشريك والفترة ثم اضغط «عرض».
            </p>
          ) : (
            <>
              <div className="kpi-row">
                <div className="kpi">
                  <span>رصيد افتتاحي</span>
                  <strong>{fmtMoney(report.opening_balance)}</strong>
                </div>
                <div className="kpi">
                  <span>إجمالي مدين</span>
                  <strong>{fmtMoney(report.totals.debit)}</strong>
                </div>
                <div className="kpi">
                  <span>إجمالي دائن</span>
                  <strong>{fmtMoney(report.totals.credit)}</strong>
                </div>
                <div className="kpi">
                  <span>رصيد ختامي</span>
                  <strong>{fmtMoney(report.closing_balance)}</strong>
                </div>
                <div className="kpi">
                  <span>
                    {report.partner_type === "supplier"
                      ? "دفعات مقدمة (1190)"
                      : "دفعات مقدمة متبقية (2140)"}
                  </span>
                  <strong>{fmtMoney(report.advance_closing_balance ?? "0")}</strong>
                </div>
              </div>
              {report.summary && (
                <div className="kpi" style={{ marginBottom: "0.75rem" }}>
                  <div className="kpi">
                    <span>{report.summary.due_label}</span>
                    <strong>{fmtMoney(report.summary.due)}</strong>
                  </div>
                  <div className="kpi">
                    <span>{report.summary.advance_label}</span>
                    <strong>{fmtMoney(report.summary.advance)}</strong>
                  </div>
                  <div className="kpi">
                    <span>الصافي</span>
                    <strong>{fmtMoney(report.summary.net)}</strong>
                  </div>
                </div>
              )}
              {(report.advance_lines ?? []).length > 0 && (
                <DataTable
                  columns={[
                    { key: "date", header: "التاريخ", date: true, render: (line) => fmtDateDMY(line.date) },
                    {
                      key: "doc_type",
                      header: "حركة الدفعة المقدمة",
                      width: "10rem",
                      render: (line) => docTypeAr(line.doc_type),
                    },
                    { key: "number", header: "الرقم", className: "nowrap", width: "9.5rem", render: (line) => line.number },
                    { key: "amount", header: "المبلغ", numeric: true, render: (line) => fmtMoney(line.amount) },
                    {
                      key: "balance",
                      header: "رصيد المقدم",
                      numeric: true,
                      render: (line) => <strong>{fmtMoney(line.balance)}</strong>,
                    },
                  ]}
                  rows={report.advance_lines ?? []}
                  rowKey={(line, i) => `adv-${line.date}-${line.number}-${i}`}
                  searchable={false}
                />
              )}
              {report.lines.length === 0 ? (
                <ReportEmpty from={applied.from} to={applied.to} hint="لا حركات لهذا الشريك في الفترة — اختر شريكًا آخر أو وسّع الفترة." />
              ) : (
                <DataTable
                  columns={[
                    { key: "date", header: "التاريخ", date: true, render: (line) => fmtDateDMY(line.date) },
                    {
                      key: "doc_type",
                      header: "المستند",
                      width: "9rem",
                      render: (line) => docTypeAr(line.doc_type),
                    },
                    { key: "number", header: "الرقم", className: "nowrap", width: "9.5rem", render: (line) => line.number },
                    { key: "debit", header: "مدين", numeric: true, render: (line) => fmtMoney(line.debit) },
                    { key: "credit", header: "دائن", numeric: true, width: "7rem", render: (line) => fmtMoney(line.credit) },
                    {
                      key: "balance",
                      header: "الرصيد",
                      numeric: true,
                      render: (line) => <strong>{fmtMoney(line.balance)}</strong>,
                    },
                  ]}
                  rows={report.lines}
                  rowKey={(line, i) => `${line.date}-${line.number}-${i}`}
                  searchable={false}
                />
              )}
            </>
          )}
        </Card>
      )}
      {showPrint && report && (
        <PrintPreview
          docType="partner_statement"
          title={`كشف حساب ${report.partner_name} (${fmtPeriodArLong(report.date_from, report.date_to)})`}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          meta={[
            { label: "الشريك", value: report.partner_name },
            { label: "الفترة", value: fmtPeriodArLong(report.date_from, report.date_to) },
          ]}
          totals={[
            { label: "رصيد افتتاحي", value: fmtMoney(report.opening_balance) },
            { label: "إجمالي مدين", value: fmtMoney(report.totals.debit) },
            { label: "إجمالي دائن", value: fmtMoney(report.totals.credit) },
            { label: "رصيد ختامي", value: fmtMoney(report.closing_balance), strong: true },
          ]}
          onClose={() => setShowPrint(false)}
        >
          <StatementTable lines={report.lines} />
        </PrintPreview>
      )}
    </div>
  );
}
