// دفتر الأستاذ العام لحساب واحد: رصيد افتتاحي + حركات برصيد متحرك.
// الرصيد في الاتجاه الطبيعي للحساب؛ القيد المعكوس يصفّر أثره.
import { useState } from "react";
import { sourceDocumentUrl } from "../../journalSources";
import { fmtDateDMY } from "../../dates";
import { Link } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type Account,
} from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { PrintPreview } from "../../components/PrintPreview";
import { monthStart, today } from "../commercial";
import { ReportToolbar } from "../../components/ReportToolbar";
import { DateInput } from "../../components/DateInput";

import { fmtPeriodArLong } from "../../datesAr";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { SearchSelect } from "../../components/SearchSelect";
interface LedgerLine {
  date: string;
  entry_number: string;
  entry_id: number;
  entry_status: string;
  /** نوع ورقة المستند الأصلي ("" لقيد بلا مستند) ورقمه — بيان السطر يفتحه. */
  source_document_type?: string;
  source_id?: string;
  description: string;
  debit: string;
  credit: string;
  balance: string;
}

/** حجم الصفحة الذي تطلبه الشاشة من الخادم. */
const PAGE_SIZE = 200;

/** خانة مدين/دائن الفارغة تُعرض شرطة باهتة بدل 0.00. */
function isZero(value: string): boolean {
  return !value || Number(value) === 0;
}

/** ترويسة الترقيم: الأرصدة والإجماليات محسوبة على الفترة كاملة لا على الصفحة. */
interface LedgerPagination {
  page: number;
  page_size: number;
  total_rows: number;
  total_pages: number;
  has_next: boolean;
  has_prev: boolean;
}

interface GeneralLedgerData {
  company: number;
  account: string;
  account_name: string;
  kind: string;
  date_from: string;
  date_to: string;
  opening_balance: string;
  lines: LedgerLine[];
  totals: { debit: string; credit: string };
  closing_balance: string;
  pagination?: LedgerPagination | null;
}

function LedgerTable({ lines }: { lines: LedgerLine[] }) {
  return (
    <div className="table-wrap">
    <table className="table ledger-table">
      <thead>
        <tr>
          <th>التاريخ</th>
          <th>القيد</th>
          <th>البيان</th>
          <th>مدين</th>
          <th>دائن</th>
          <th className="num">الرصيد</th>
        </tr>
      </thead>
      <tbody>
        {lines.map((line) => (
          <tr key={`${line.entry_id}-${line.date}`}>
            <td className="nowrap">{fmtDateDMY(line.date)}</td>
            <td>
              {/* رقم القيد يفتح القيد نفسه (بسطوره ومصدره) من شاشة القيود. */}
              <Link className="entry-link" to={`/accounting/journals?open=${line.entry_id}`} title="فتح القيد">
                {line.entry_number}
              </Link>
              {line.entry_status === "REVERSED" ? " (معكوس)" : ""}
            </td>
            <td>{line.description || "—"}</td>
            <td className="num">{fmtMoney(line.debit)}</td>
            <td className="num">{fmtMoney(line.credit)}</td>
            <td className="num">
              <strong>{fmtMoney(line.balance)}</strong>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  );
}

export function GeneralLedgerPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // الفتح من رابط يحمل الحساب والفترة (من ميزان المراجعة) يبدأ بالفلتر المطلوب.
  const urlParams = new URLSearchParams(window.location.search);
  const linkedAccount = urlParams.get("account") ?? "";
  const linkedFrom = urlParams.get("date_from") ?? "";
  const linkedTo = urlParams.get("date_to") ?? "";
  const [dateFrom, setDateFrom] = useState(linkedFrom || monthStart());
  const [dateTo, setDateTo] = useState(linkedTo || today());
  const [accountCode, setAccountCode] = useState(linkedAccount || "6000");
  const [page, setPage] = useState(1);
  const [showPrint, setShowPrint] = useState(false);
  // الطباعة تحتاج الفترة كاملة، فتُجلب بلا ترقيم عند الضغط.
  const [printReport, setPrintReport] = useState<GeneralLedgerData | null>(null);
  const [printBusy, setPrintBusy] = useState(false);
  const [printError, setPrintError] = useState<string | null>(null);
  const [applied, setApplied] = useState({
    from: linkedFrom || monthStart(),
    to: linkedTo || today(),
    account: linkedAccount || "6000",
  });

  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const periodQuery = `company=${companyId}&account=${applied.account}&date_from=${applied.from}&date_to=${applied.to}`;
  const rep = useLoad<GeneralLedgerData>(
    () =>
      apiGet<GeneralLedgerData>(
        `/reports/general-ledger/?${periodQuery}&page=${page}&page_size=${PAGE_SIZE}`,
      ),
    [companyId, applied.from, applied.to, applied.account, page],
  );
  const report = rep.data;
  const pg = report?.pagination ?? null;

  async function openPrint() {
    setPrintBusy(true);
    setPrintError(null);
    try {
      const full = await apiGet<GeneralLedgerData>(
        `/reports/general-ledger/?${periodQuery}`,
      );
      setPrintReport(full);
      setShowPrint(true);
    } catch (e: unknown) {
      setPrintError(e instanceof Error ? e.message : "تعذر تجهيز الطباعة");
    } finally {
      setPrintBusy(false);
    }
  }

  return (
    <div>
      <PageHeader
        title="دفتر الأستاذ العام"
        subtitle="رصيد افتتاحي + حركات الحساب برصيد متحرك"
      />
      <div className="filter-bar">
          <label className="field">
            <span>الحساب *</span>
            <SearchSelect
              bare
              required
              ariaLabel="الحساب"
              value={accountCode}
              onChange={setAccountCode}
              emptyLabel={null}
              placeholder="كود الحساب أو اسمه"
              options={(accounts.data ?? []).map((a) => ({
                value: a.code,
                label: a.name_ar,
                code: a.code,
              }))}
            />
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
            <Button variant="primary" type="button" onClick={() => {
                setPage(1);
                setApplied({ from: dateFrom, to: dateTo, account: accountCode });
              }}
            >
              عرض
            </Button>
            {/* رجوع لميزان المراجعة بنفس الفترة المختارة هنا */}
            <Link
              className="btn btn-outline-secondary"
              to={`/accounting/trial-balance?date_from=${applied.from}&date_to=${applied.to}`}
            >
              ميزان المراجعة
            </Link>
          </div>
      </div>
      <Card title="الحركات">
        <ReportToolbar
          path="/reports/general-ledger/"
          query={periodQuery}
          disabled={!report || printBusy}
          onPrint={() => void openPrint()}
        />
        {rep.loading && !report ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <EmptyState
            title="لا يوجد تقرير بعد."
            description="اختر الحساب والفترة ثم اضغط «عرض»."
          />
        ) : (
          <>
            <div className="kpi-row">
              <div className="kpi">
                <span>رصيد افتتاحي</span>
                <strong className="num">{fmtMoney(report.opening_balance)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي مدين</span>
                <strong className="num">{fmtMoney(report.totals.debit)}</strong>
              </div>
              <div className="kpi">
                <span>إجمالي دائن</span>
                <strong className="num">{fmtMoney(report.totals.credit)}</strong>
              </div>
              <div className="kpi kpi--accent">
                <span>رصيد ختامي</span>
                <strong className="num">{fmtMoney(report.closing_balance)}</strong>
              </div>
            </div>
            {printError && <ErrorBox message={printError} />}
            {report.lines.length === 0 ? (
              <EmptyState title="لا حركات في هذه الفترة." description="غيّر الفترة أو الحساب." />
            ) : (
              <div className="table-wrap ledger-scroll">
                <table className="table ledger-table">
                  <thead>
                    <tr>
                      <th>التاريخ</th>
                      <th>القيد</th>
                      <th>البيان</th>
                      <th>مدين</th>
                      <th>دائن</th>
                      <th className="num balance">الرصيد</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.lines.map((line, idx) => (
                      // المفتاح بالفهرس: قيد واحد له أكثر من سطر بنفس التاريخ،
                      // فتكرار المفتاح كان يترك صفوف الصفحة السابقة في الجدول.
                      <tr key={`${idx}-${line.entry_id}`}>
                        <td className="nowrap">{fmtDateDMY(line.date)}</td>
                        <td>
                          {/* رقم القيد يفتح القيد بسطوره ومصدره من شاشة القيود. */}
                          <Link className="entry-link" to={`/accounting/journals?open=${line.entry_id}`} title="فتح القيد">
                            {line.entry_number}
                          </Link>
                          {line.entry_status === "REVERSED" ? " (معكوس)" : ""}
                        </td>
                        <td>
                          {/* البيان نفسه رابط للمستند الأصلي حين يكون للقيد مستند؛
                              القيد اليدوي يبقى نصًا عاديًا. */}
                          {(() => {
                            const docUrl = sourceDocumentUrl(line);
                            const text = line.description || "—";
                            return docUrl ? (
                              <Link className="entry-link" to={docUrl} title="فتح المستند الأصلي">
                                {text}
                              </Link>
                            ) : (
                              text
                            );
                          })()}
                        </td>
                        <td className={isZero(line.debit) ? "num is-empty" : "num"}>
                          {isZero(line.debit) ? "–" : fmtMoney(line.debit)}
                        </td>
                        <td className={isZero(line.credit) ? "num is-empty" : "num"}>
                          {isZero(line.credit) ? "–" : fmtMoney(line.credit)}
                        </td>
                        <td className="num balance">{fmtMoney(line.balance)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {pg && pg.total_pages > 1 && (
              <div className="pager ledger-pager">
                <Button variant="outline-secondary" size="sm" type="button" disabled={!pg.has_prev || rep.loading} onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  السابق
                </Button>
                <span className="muted">
                  صفحة {pg.page} من {pg.total_pages} — {pg.total_rows} سطر
                </span>
                <Button variant="outline-secondary" size="sm" type="button" disabled={!pg.has_next || rep.loading} onClick={() => setPage((p) => p + 1)}
                >
                  التالي
                </Button>
              </div>
            )}
          </>
        )}
      </Card>
      {showPrint && printReport && (
        <PrintPreview
          docType="general_ledger"
          title={`دفتر الأستاذ العام — ${printReport.account} ${printReport.account_name} (${fmtPeriodArLong(printReport.date_from, printReport.date_to)})`}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          meta={[
            { label: "الحساب", value: `${printReport.account} — ${printReport.account_name}` },
            { label: "الفترة", value: fmtPeriodArLong(printReport.date_from, printReport.date_to) },
          ]}
          totals={[
            { label: "رصيد افتتاحي", value: fmtMoney(printReport.opening_balance) },
            { label: "إجمالي مدين", value: fmtMoney(printReport.totals.debit) },
            { label: "إجمالي دائن", value: fmtMoney(printReport.totals.credit) },
            { label: "رصيد ختامي", value: fmtMoney(printReport.closing_balance), strong: true },
          ]}
          onClose={() => {
            setShowPrint(false);
            setPrintReport(null);
          }}
        >
          <LedgerTable lines={printReport.lines} />
        </PrintPreview>
      )}
    </div>
  );
}
