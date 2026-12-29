// دفتر الأستاذ المساعد — كشف حساب عميل أو مورّد: رصيد افتتاحي +
// حركات المستندات (فواتير آجلة، مرتجعات، إيصالات/مدفوعات) برصيد متحرك.
// فواتير النقد/البنك لا تمسّ الذمم فلا تظهر هنا.
import { useState } from "react";
import { Link } from "react-router-dom";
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
import { searchParam } from "../../deepLink";
import { Button } from "../../components/Button";
import { JournalEntryCard } from "../../components/JournalEntryCard";
import { SummaryStrip } from "../../components/SummaryStrip";
/** نوع الحركة كما يرسله الخادم: نص عربي صريح («فاتورة مبيعات»، «شيك وارد رقم 12»،
 *  «إيصال تحصيل»). كان يمرّ على docTypeAr الذي يقرأ أكوادًا إنجليزية (SALES_INVOICE)،
 *  فيرجع «مستند آخر» لكل سطر — فما كانش يبان دا فاتورة ولا شيك. */
/** شاشة تفاصيل كل مستند له شاشة فعلية (قرار ٢٩/١٢): السطر يفتح مستنده
 *  مباشرة، وما ليس له شاشة تفاصيل يبقى على كارت القيد. */
export const DOCUMENT_ROUTES: Record<string, (id: number) => string> = {
  sales_invoice: (id) => `/retail/invoices/${id}`,
  sales_return: (id) => `/retail/returns/${id}`,
  receipt: (id) => `/retail/receipts/${id}`,
  purchase_invoice: (id) => `/purchasing/invoices/${id}`,
  payment: (id) => `/purchasing/payments/${id}`,
};

export function movementTypeAr(docType?: string | null): string {
  const text = String(docType ?? "").trim();
  if (!text) return "—";
  return /^[A-Z][A-Z0-9_]*$/.test(text) ? docTypeAr(text) : text;
}

function StatementTable({ lines }: { lines: StatementLine[] }) {
  return (
    <div className="table-wrap">
    <table>
      <thead>
        <tr>
          <th>التاريخ</th>
          <th>النوع</th>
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
            <td>{movementTypeAr(line.doc_type)}</td>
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
  /** القيد الذي جاء منه السطر: منه يُفتح المستند الأصلي (قرار ٢٩/١٢). */
  journal_entry_id?: number | null;
  /** نوع المستند ومعرّفه: يفتحان شاشته مباشرة حين تكون له شاشة. */
  document_type?: string | null;
  document_id?: number | null;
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
  advance_lines?: {
    date: string;
    doc_type: string;
    number: string;
    amount: string;
    balance: string;
    journal_entry_id?: number | null;
  }[];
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
  // الرابط بيوصل من أي شاشة فيها اسم طرف (حركات العملاء والموردين · الشيكات ·
  // الفواتير): ?partner=<id>&partner_type=customer|supplier&from=&to= — الكشف
  // يفتح على نفس الطرف والفترة بدل ما المستخدم يعيد الاختيار.
  const linkedType: "customer" | "supplier" =
    searchParam("partner_type") === "supplier" || searchParam("type") === "supplier" ? "supplier" : "customer";
  const linkedPartner = searchParam("partner");
  const linkedFrom = searchParam("from");
  const linkedTo = searchParam("to");
  const [dateFrom, setDateFrom] = useState(linkedFrom);
  const [dateTo, setDateTo] = useState(linkedTo || today());
  const [showPrint, setShowPrint] = useState(false);
  // القيد المفتوح من سطر الكشف: منه يُفتح المستند الأصلي (قرار ٢٩/١٢).
  const [openEntry, setOpenEntry] = useState<number | null>(null);
  const [partnerType, setPartnerType] = useState<"customer" | "supplier">(linkedType);
  const [partnerId, setPartnerId] = useState(linkedPartner);
  const [applied, setApplied] = useState<{
    from: string;
    to: string;
    type: "customer" | "supplier";
    partner: string;
  }>({ from: linkedFrom, to: linkedTo || today(), type: linkedType, partner: linkedPartner });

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
              {/* شريط ملخّص رقيق في سطر واحد فوق الجدول — الجدول هو البطل. */}
              <SummaryStrip
                items={[
                  { label: "رصيد افتتاحي", value: fmtMoney(report.opening_balance) },
                  { label: "مدين", value: fmtMoney(report.totals.debit) },
                  { label: "دائن", value: fmtMoney(report.totals.credit) },
                  {
                    label:
                      report.summary?.due_label ??
                      (report.partner_type === "supplier" ? "مستحق للمورّد" : "مستحق على العميل"),
                    value: fmtMoney(report.summary?.due ?? report.closing_balance),
                  },
                  {
                    label: "الصافي",
                    value: fmtMoney(report.summary?.net ?? report.closing_balance),
                    strong: true,
                  },
                  ...(report.summary && Number(report.summary.advance ?? 0) !== 0
                    ? [
                        {
                          label: report.summary.advance_label,
                          value: fmtMoney(report.summary.advance),
                        },
                      ]
                    : []),
                ]}
              />
              {(report.advance_lines ?? []).length > 0 && (
                <DataTable
                  columns={[
                    { key: "date", header: "التاريخ", date: true, render: (line) => fmtDateDMY(line.date) },
                    {
                      key: "doc_type",
                      header: "حركة الدفعة المقدمة",
                      width: "10rem",
                      render: (line) => movementTypeAr(line.doc_type),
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
                      header: "النوع",
                      width: "9rem",
                      render: (line) => movementTypeAr(line.doc_type),
                    },
                    /* عمود «الرقم» بقى يحمل ربط الإيصال بفواتيره (قرار ٢٨/١٢):
                       «RCPT-00012 · INV-00002 (40.00) · غير مخصص (60.00)» —
                       فبيلفّ سطرين بدل ما يتقصّر في 9.5rem. */
                    { key: "number", header: "الرقم", wrap: true, render: (line) => line.number },
                    { key: "debit", header: "مدين", numeric: true, render: (line) => fmtMoney(line.debit) },
                    { key: "credit", header: "دائن", numeric: true, width: "7rem", render: (line) => fmtMoney(line.credit) },
                    {
                      key: "balance",
                      header: "الرصيد",
                      numeric: true,
                      render: (line) => <strong>{fmtMoney(line.balance)}</strong>,
                    },
                    {
                      // كل سطر يفتح مستنده: القيد الذي وُلد منه السطر، ومن كارت
                      // القيد يُفتح المستند الأصلي (قرار أحمد ٢٩/١٢).
                      key: "entry",
                      header: "المستند",
                      render: (line) => {
                        // رابط مباشر لشاشة المستند حين تكون له شاشة تفاصيل،
                        // وإلا كارت القيد (المستندات بلا شاشة تفاصيل).
                        const route =
                          line.document_type && line.document_id
                            ? DOCUMENT_ROUTES[line.document_type]
                            : undefined;
                        if (route && line.document_id) {
                          return (
                            <Link className="btn btn-sm btn-outline-secondary" to={route(line.document_id)}>
                              المستند
                            </Link>
                          );
                        }
                        if (line.journal_entry_id) {
                          return (
                            <Button
                              variant="outline-secondary"
                              size="sm"
                              type="button"
                              onClick={() => setOpenEntry(line.journal_entry_id ?? null)}
                            >
                              القيد
                            </Button>
                          );
                        }
                        return <span className="muted">—</span>;
                      },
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
            // نفس ترتيب شريط الملخّص على الشاشة: افتتاحي ← مدين ← دائن ← مستحق ← الصافي.
            { label: "رصيد افتتاحي", value: fmtMoney(report.opening_balance) },
            { label: "إجمالي مدين", value: fmtMoney(report.totals.debit) },
            { label: "إجمالي دائن", value: fmtMoney(report.totals.credit) },
            {
              label:
                report.summary?.due_label ??
                (report.partner_type === "supplier" ? "مستحق للمورّد" : "مستحق على العميل"),
              value: fmtMoney(report.summary?.due ?? report.closing_balance),
            },
            { label: "الصافي", value: fmtMoney(report.summary?.net ?? report.closing_balance), strong: true },
          ]}
          onClose={() => setShowPrint(false)}
        >
          <StatementTable lines={report.lines} />
        </PrintPreview>
      )}
      {openEntry !== null && (
        <Card title="القيد المحاسبي للسطر">
          <JournalEntryCard entryId={openEntry} onClose={() => setOpenEntry(null)} />
        </Card>
      )}
    </div>
  );
}
