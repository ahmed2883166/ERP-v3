import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { apiGet, companyIdOf, fmtMoney, type TrialBalance } from "../api";
import { useAuth } from "../auth";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { ACCOUNT_KIND_AR, labelOf } from "../labels";

/** تاريخ محلي بصيغة YYYY-MM-DD (بلا إزاحة منطقة زمنية من toISOString). */
function isoDate(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function moneyValue(value: number | string | null | undefined): number {
  const parsed = typeof value === "string" ? Number.parseFloat(value) : value;
  return parsed == null || Number.isNaN(parsed) ? 0 : parsed;
}

function debitPart(signedBalance: number): number {
  return signedBalance > 0 ? signedBalance : 0;
}

function creditPart(signedBalance: number): number {
  return signedBalance < 0 ? -signedBalance : 0;
}

export default function TrialBalancePage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // الافتراضي: الشهر الحالي (من أوله حتى اليوم) ويُعرض الميزان فور الفتح.
  // الفترة من الرابط إن وُجدت (رجوع من دفتر الأستاذ بنفس الفلتر)، وإلا الشهر الحالي.
  const urlParams = new URLSearchParams(window.location.search);
  const linkedFrom = urlParams.get("date_from") ?? "";
  const linkedTo = urlParams.get("date_to") ?? "";
  const [dateFrom, setDateFrom] = useState(() => {
    if (linkedFrom) return linkedFrom;
    const now = new Date();
    return isoDate(new Date(now.getFullYear(), now.getMonth(), 1));
  });
  const [dateTo, setDateTo] = useState(() => linkedTo || isoDate(new Date()));
  const [data, setData] = useState<TrialBalance | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const autoRan = useRef(false);

  const load = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!companyId) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ company: String(companyId) });
      if (dateFrom) params.set("date_from", dateFrom);
      if (dateTo) params.set("date_to", dateTo);
      const tb = await apiGet<TrialBalance>(
        `/accounting/trial-balance/?${params.toString()}`,
      );
      setData(tb);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "تعذّر تحميل ميزان المراجعة",
      );
    } finally {
      setLoading(false);
    }
  };

  // تشغيل تلقائي مرة واحدة عند توفر الشركة (لا يتكرر مع إعادة التصيير).
  useEffect(() => {
    if (!companyId || autoRan.current) return;
    autoRan.current = true;
    void load();
    // load تقرأ التواريخ الافتراضية الحالية؛ التشغيل مرة واحدة مقصود.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  const rows = (data?.rows ?? []).map((row) => {
    const movementDebit = moneyValue(row.movement_debit ?? row.debit);
    const movementCredit = moneyValue(row.movement_credit ?? row.credit);
    const closingBalance = moneyValue(row.closing_balance ?? row.balance);
    const openingBalance = moneyValue(
      row.opening_balance ?? closingBalance - movementDebit + movementCredit,
    );
    return {
      ...row,
      openingDebit: moneyValue(row.opening_debit ?? debitPart(openingBalance)),
      openingCredit: moneyValue(
        row.opening_credit ?? creditPart(openingBalance),
      ),
      movementDebit,
      movementCredit,
      closingDebit: moneyValue(row.closing_debit ?? debitPart(closingBalance)),
      closingCredit: moneyValue(
        row.closing_credit ?? creditPart(closingBalance),
      ),
    };
  });
  const sumRows = (pick: (row: (typeof rows)[number]) => number) =>
    rows.reduce((total, row) => total + pick(row), 0);
  const totals = {
    openingDebit: moneyValue(
      data?.totals.opening?.debit ??
        data?.totals.opening_debit ??
        sumRows((row) => row.openingDebit),
    ),
    openingCredit: moneyValue(
      data?.totals.opening?.credit ??
        data?.totals.opening_credit ??
        sumRows((row) => row.openingCredit),
    ),
    movementDebit: moneyValue(
      data?.totals.movement?.debit ??
        data?.totals.movement_debit ??
        data?.totals.debit ??
        sumRows((row) => row.movementDebit),
    ),
    movementCredit: moneyValue(
      data?.totals.movement?.credit ??
        data?.totals.movement_credit ??
        data?.totals.credit ??
        sumRows((row) => row.movementCredit),
    ),
    closingDebit: moneyValue(
      data?.totals.closing?.debit ??
        data?.totals.closing_debit ??
        sumRows((row) => row.closingDebit),
    ),
    closingCredit: moneyValue(
      data?.totals.closing?.credit ??
        data?.totals.closing_credit ??
        sumRows((row) => row.closingCredit),
    ),
  };

  return (
    <div>
      <PageHeader
        title="ميزان المراجعة"
        subtitle="رصيد أول المدة وحركة الفترة ورصيد آخر المدة لكل حساب"
      />
      <Card title="الفترة">
        <form className="form-grid" onSubmit={(e) => void load(e)}>
          <label className="field">
            <span>من تاريخ</span>
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
            />
          </label>
          <label className="field">
            <span>إلى تاريخ</span>
            <input
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
            />
          </label>
          <div className="form-actions">
            <button
              className="btn btn-primary"
              type="submit"
              disabled={loading}
            >
              {loading ? "جارٍ التحميل…" : "عرض الميزان"}
            </button>
          </div>
        </form>
        <ErrorBox message={error} />
      </Card>

      {loading ? (
        <Loading />
      ) : data ? (
        <Card title="النتيجة">
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th rowSpan={2}>الحساب</th>
                  <th rowSpan={2}>الكود</th>
                  <th rowSpan={2}>النوع</th>
                  <th colSpan={2}>رصيد أول المدة</th>
                  <th colSpan={2}>حركة الفترة</th>
                  <th colSpan={2}>رصيد آخر المدة</th>
                </tr>
                <tr>
                  <th aria-label="رصيد أول المدة — مدين">مدين</th>
                  <th aria-label="رصيد أول المدة — دائن">دائن</th>
                  <th aria-label="حركة الفترة — مدين">مدين</th>
                  <th aria-label="حركة الفترة — دائن">دائن</th>
                  <th aria-label="رصيد آخر المدة — مدين">مدين</th>
                  <th aria-label="رصيد آخر المدة — دائن">دائن</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={`${r.code ?? r.account}-${i}`}>
                    <td>
                      {r.code ? (
                        // اسم الحساب يفتح دفتر الأستاذ بنفس الفترة والحساب
                        <Link
                          to={`/reports/general-ledger?account=${encodeURIComponent(r.code)}&date_from=${dateFrom}&date_to=${dateTo}`}
                        >
                          {r.account}
                        </Link>
                      ) : (
                        r.account
                      )}
                    </td>
                    <td>{r.code ?? "—"}</td>
                    <td>{labelOf(ACCOUNT_KIND_AR, r.kind)}</td>
                    <td>{fmtMoney(r.openingDebit)}</td>
                    <td>{fmtMoney(r.openingCredit)}</td>
                    <td>{fmtMoney(r.movementDebit)}</td>
                    <td>{fmtMoney(r.movementCredit)}</td>
                    <td>{fmtMoney(r.closingDebit)}</td>
                    <td>{fmtMoney(r.closingCredit)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <td colSpan={3}>
                    <strong>الإجمالي</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(totals.openingDebit)}</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(totals.openingCredit)}</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(totals.movementDebit)}</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(totals.movementCredit)}</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(totals.closingDebit)}</strong>
                  </td>
                  <td>
                    <strong>{fmtMoney(totals.closingCredit)}</strong>
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
          {data.rows.length === 0 && (
            <p className="muted">لا توجد أرصدة في هذه الفترة.</p>
          )}
        </Card>
      ) : (
        <p className="muted">اختر الفترة ثم اضغط «عرض الميزان».</p>
      )}
    </div>
  );
}
