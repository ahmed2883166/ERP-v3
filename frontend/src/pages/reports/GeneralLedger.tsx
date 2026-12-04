// دفتر الأستاذ العام لحساب واحد: رصيد افتتاحي + حركات برصيد متحرك.
// الرصيد في الاتجاه الطبيعي للحساب؛ القيد المعكوس يصفّر أثره.
import { useState } from "react";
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

interface LedgerLine {
  date: string;
  entry_number: string;
  entry_id: number;
  entry_status: string;
  description: string;
  debit: string;
  credit: string;
  balance: string;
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
}

function LedgerTable({ lines }: { lines: LedgerLine[] }) {
  return (
    <table>
      <thead>
        <tr>
          <th>التاريخ</th>
          <th>القيد</th>
          <th>البيان</th>
          <th>مدين</th>
          <th>دائن</th>
          <th>الرصيد</th>
        </tr>
      </thead>
      <tbody>
        {lines.map((line) => (
          <tr key={`${line.entry_id}-${line.date}`}>
            <td>{line.date}</td>
            <td>
              {line.entry_number}
              {line.entry_status === "REVERSED" ? " (معكوس)" : ""}
            </td>
            <td>{line.description || "—"}</td>
            <td>{fmtMoney(line.debit)}</td>
            <td>{fmtMoney(line.credit)}</td>
            <td>
              <strong>{fmtMoney(line.balance)}</strong>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function GeneralLedgerPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [dateFrom, setDateFrom] = useState(monthStart());
  const [dateTo, setDateTo] = useState(today());
  const [accountCode, setAccountCode] = useState("6000");
  const [showPrint, setShowPrint] = useState(false);
  const [applied, setApplied] = useState({
    from: monthStart(),
    to: today(),
    account: "6000",
  });

  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const rep = useLoad<GeneralLedgerData>(
    () =>
      apiGet<GeneralLedgerData>(
        `/reports/general-ledger/?company=${companyId}&account=${applied.account}&date_from=${applied.from}&date_to=${applied.to}`,
      ),
    [companyId, applied.from, applied.to, applied.account],
  );
  const report = rep.data;

  return (
    <div>
      <PageHeader
        title="دفتر الأستاذ العام"
        subtitle="رصيد افتتاحي + حركات الحساب برصيد متحرك"
      />
      <Card title="الحساب والفترة">
        <div className="form-grid">
          <label className="field">
            <span>الحساب *</span>
            <select
              value={accountCode}
              onChange={(e) => setAccountCode(e.target.value)}
            >
              {(accounts.data ?? []).map((a) => (
                <option key={a.id} value={a.code}>
                  {a.code} — {a.name_ar}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>من</span>
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
            />
          </label>
          <label className="field">
            <span>إلى</span>
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
            />
          </label>
          <div className="form-actions">
            <button
              className="btn btn-primary"
              type="button"
              onClick={() =>
                setApplied({ from: dateFrom, to: dateTo, account: accountCode })
              }
            >
              عرض
            </button>
            <button
              className="btn btn-outline-secondary"
              type="button"
              disabled={!report}
              onClick={() => setShowPrint(true)}
            >
              طباعة / PDF
            </button>
          </div>
        </div>
      </Card>
      <Card title="الحركات">
        {rep.loading ? (
          <Loading />
        ) : rep.error ? (
          <ErrorBox message={rep.error} />
        ) : !report ? (
          <p className="muted">لا توجد بيانات.</p>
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
            </div>
            {report.lines.length === 0 ? (
              <p className="muted">لا حركات في هذه الفترة.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>التاريخ</th>
                      <th>القيد</th>
                      <th>البيان</th>
                      <th>مدين</th>
                      <th>دائن</th>
                      <th>الرصيد</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.lines.map((line) => (
                      <tr key={`${line.entry_id}-${line.date}`}>
                        <td>{line.date}</td>
                        <td>
                          {line.entry_number}
                          {line.entry_status === "REVERSED" ? " (معكوس)" : ""}
                        </td>
                        <td>{line.description || "—"}</td>
                        <td>{fmtMoney(line.debit)}</td>
                        <td>{fmtMoney(line.credit)}</td>
                        <td>
                          <strong>{fmtMoney(line.balance)}</strong>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </Card>
      {showPrint && report && (
        <PrintPreview
          docType="general_ledger"
          title={`دفتر الأستاذ العام — ${report.account} ${report.account_name} (${report.date_from} ← ${report.date_to})`}
          companyName={typeof user?.company === "object" ? user.company?.name : ""}
          meta={[
            { label: "الحساب", value: `${report.account} — ${report.account_name}` },
            { label: "الفترة", value: `${report.date_from} ← ${report.date_to}` },
          ]}
          totals={[
            { label: "رصيد افتتاحي", value: fmtMoney(report.opening_balance) },
            { label: "إجمالي مدين", value: fmtMoney(report.totals.debit) },
            { label: "إجمالي دائن", value: fmtMoney(report.totals.credit) },
            { label: "رصيد ختامي", value: fmtMoney(report.closing_balance), strong: true },
          ]}
          onClose={() => setShowPrint(false)}
        >
          <LedgerTable lines={report.lines} />
        </PrintPreview>
      )}
    </div>
  );
}
