// موازنات الشركة: مبلغ مخطط لكل حساب ولكل شهر من السنة المالية.
// الأشهر 1..12 أشهر السنة المالية (الشهر 1 = أول شهر في السنة المالية).
// الموازنة رقابة لا قيد: تجاوز سطر موازنة لا يمنع الترحيل أبدًا —
// التقرير فقط يبرز التجاوز بوضوح (مصروف فوق المخطط، أو إيراد دون المخطط).
import { useMemo, useState, type FormEvent } from "react";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type Account,
  type FiscalYear,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";

interface BudgetRow {
  account_code: string;
  account_name: string;
  kind: string;
  budgeted: string;
  actual: string;
  variance: string;
  variance_pct: string | null;
  overrun: boolean;
}

interface BudgetReport {
  fiscal_year: string;
  up_to_month: number | null;
  date_from: string;
  date_to: string;
  rows: BudgetRow[];
  totals: { budgeted: string; actual: string; variance: string };
}

interface BudgetLine {
  id: number;
  account: number;
  account_code: string;
  account_name: string;
  month: number;
  amount: string;
}

const MONTH_NAMES = [
  "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
  "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
];

function monthLabel(fy: FiscalYear, month: number): string {
  const start = new Date(`${fy.start_date}T00:00:00`);
  const d = new Date(start.getFullYear(), start.getMonth() + month - 1, 1);
  return `${MONTH_NAMES[d.getMonth()]} ${d.getFullYear()}`;
}

export function BudgetsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("budgets:manage");
  const companyId = companyIdOf(user);

  const [fyId, setFyId] = useState("");
  const [upToMonth, setUpToMonth] = useState("");
  const [accountId, setAccountId] = useState("");
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  // صفوف محلية لحسابات أُضيفت ولم تُحفظ بعد.
  const [localRows, setLocalRows] = useState<{ account: number; months: Record<number, string> }[]>([]);

  const meta = useLoad(async () => {
    const [years, accounts] = await Promise.all([
      apiGet<FiscalYear[]>(`/core/fiscal-years/?company=${companyId}`),
      apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    ]);
    return { years, accounts };
  }, [companyId]);

  const fy = meta.data?.years.find((y) => String(y.id) === fyId) ?? null;
  const lines = useLoad<BudgetLine[]>(
    async () =>
      fyId
        ? apiGet<BudgetLine[]>(`/budgets/lines/?company=${companyId}&fiscal_year=${fyId}`)
        : [],
    [companyId, fyId, refreshKey],
  );
  const report = useLoad<BudgetReport | null>(
    async () =>
      fyId
        ? apiGet<BudgetReport>(
            `/budgets/report/?company=${companyId}&fiscal_year=${fyId}` +
              (upToMonth ? `&month=${upToMonth}` : ""),
          )
        : null,
    [companyId, fyId, upToMonth, refreshKey],
  );

  const grouped = useMemo(() => {
    const map = new Map<number, { account: BudgetLine; months: Record<number, string> }>();
    for (const l of lines.data ?? []) {
      let g = map.get(l.account);
      if (!g) {
        g = { account: l, months: {} };
        map.set(l.account, g);
      }
      g.months[l.month] = l.amount;
    }
    return [...map.values()];
  }, [lines.data]);

  const setAmount = (account: number, month: number, value: string) => {
    setAmounts((a) => ({ ...a, [`${account}:${month}`]: value }));
  };

  const getAmount = (account: number, month: number): string => {
    const key = `${account}:${month}`;
    if (key in amounts) return amounts[key];
    return grouped.find((g) => g.account.account === account)?.months[month] ?? "";
  };

  const saveGrid = async (e: FormEvent) => {
    e.preventDefault();
    if (!fyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const payload: { account: number; month: number; amount: string }[] = [];
      for (const g of allRows) {
        for (let m = 1; m <= 12; m++) {
          const v = getAmount(g.account.account, m);
          if (v !== "") payload.push({ account: g.account.account, month: m, amount: v });
        }
      }
      await apiPost<{ saved: number }>("/budgets/lines/save-grid/", {
        company: companyId,
        fiscal_year: Number(fyId),
        lines: payload,
      });
      setAmounts({});
      setLocalRows([]);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الموازنة");
    } finally {
      setSaving(false);
    }
  };

  const addAccount = () => {
    if (!accountId) return;
    const id = Number(accountId);
    if (grouped.some((g) => g.account.account === id)) return;
    if (localRows.some((r) => r.account === id)) return;
    setLocalRows((rows) => [...rows, { account: id, months: {} }]);
  };

  const allRows = useMemo(() => {
    const existing = new Set(grouped.map((g) => g.account.account));
    const merged = [...grouped];
    for (const r of localRows) {
      if (!existing.has(r.account)) {
        const acc = meta.data?.accounts.find((a) => a.id === r.account);
        if (acc) {
          merged.push({
            account: {
              id: 0, account: r.account, account_code: acc.code,
              account_name: acc.name_ar, month: 0, amount: "0",
            },
            months: r.months,
          });
        }
      }
    }
    return merged;
  }, [grouped, localRows, meta.data]);

  const years = meta.data?.years ?? [];
  const accounts = meta.data?.accounts ?? [];
  return (
    <div>
      <PageHeader
        title="موازنات الشركة"
        subtitle="مبلغ مخطط لكل حساب ولكل شهر من السنة المالية — الموازنة رقابة لا قيد، فالتجاوز لا يمنع الترحيل"
      />
      <Card title="السنة المالية">
        <div className="form-grid">
          <label className="field">
            <span>السنة المالية</span>
            <select value={fyId} onChange={(e) => setFyId(e.target.value)}>
              <option value="">اختر سنة مالية…</option>
              {years.map((y) => (
                <option key={y.id} value={y.id}>
                  {y.name} ({y.start_date} — {y.end_date})
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>حتى الشهر (اختياري — للتقرير)</span>
            <select value={upToMonth} onChange={(e) => setUpToMonth(e.target.value)}>
              <option value="">كل السنة</option>
              {fy &&
                Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
                  <option key={m} value={m}>
                    {monthLabel(fy, m)}
                  </option>
                ))}
            </select>
          </label>
        </div>
      </Card>
      {fy && (
        <Card title="شبكة الموازنة — مبلغ مخطط لكل شهر">
          {lines.loading ? (
            <Loading />
          ) : (
            <form onSubmit={saveGrid}>
              <div className="form-grid">
                <label className="field">
                  <span>إضافة حساب للشبكة</span>
                  <select
                    value={accountId}
                    onChange={(e) => setAccountId(e.target.value)}
                    disabled={!canManage}
                  >
                    <option value="">اختر حسابًا…</option>
                    {accounts.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.code} — {a.name_ar}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="form-actions">
                  <button
                    className="btn"
                    type="button"
                    onClick={addAccount}
                    disabled={!canManage || !accountId}
                  >
                    إضافة
                  </button>
                </div>
              </div>
              {allRows.length === 0 ? (
                <p className="muted">لا توجد سطور موازنة بعد — أضف حسابًا من القائمة أعلاه.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الحساب</th>
                        {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
                          <th key={m}>{monthLabel(fy, m)}</th>
                        ))}
                        <th>الإجمالي</th>
                      </tr>
                    </thead>
                    <tbody>
                      {allRows.map((g) => (
                        <tr key={g.account.account}>
                          <td>
                            {g.account.account_code} — {g.account.account_name}
                          </td>
                          {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
                            <td key={m}>
                              <input
                                type="number"
                                min="0"
                                step="0.01"
                                style={{ width: "6.5em" }}
                                value={getAmount(g.account.account, m)}
                                onChange={(e) =>
                                  setAmount(g.account.account, m, e.target.value)
                                }
                                disabled={!canManage}
                              />
                            </td>
                          ))}
                          <td>
                            {fmtMoney(
                              Array.from({ length: 12 }, (_, i) => i + 1).reduce(
                                (s, m) =>
                                  s + Number(getAmount(g.account.account, m) || 0),
                                0,
                              ),
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {formError && <ErrorBox message={formError} />}
              <div className="form-actions">
                <button
                  className="btn btn-primary"
                  type="submit"
                  disabled={!canManage || saving}
                >
                  {saving ? "جارٍ الحفظ…" : "حفظ الموازنة"}
                </button>
              </div>
              <p className="muted">
                مبلغ صفر في شهر يحذف سطر ذلك الشهر. الأشهر أرقام السنة المالية
                (الشهر 1 = {fy ? monthLabel(fy, 1) : ""}).
              </p>
            </form>
          )}
        </Card>
      )}
      {fy && (
        <Card title="مخطط مقابل فعلي">
          {report.loading ? (
            <Loading />
          ) : report.error ? (
            <ErrorBox message={report.error} />
          ) : !report.data || report.data.rows.length === 0 ? (
            <p className="muted">لا توجد سطور موازنة لهذه السنة.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الحساب</th>
                    <th>المخطط</th>
                    <th>الفعلي</th>
                    <th>الانحراف</th>
                    <th>الانحراف %</th>
                    <th>الحالة</th>
                  </tr>
                </thead>
                <tbody>
                  {report.data.rows.map((r) => (
                    <tr key={r.account_code} className={r.overrun ? "row-danger" : undefined}>
                      <td>
                        {r.account_code} — {r.account_name}
                      </td>
                      <td>{fmtMoney(r.budgeted)}</td>
                      <td>{fmtMoney(r.actual)}</td>
                      <td>{fmtMoney(r.variance)}</td>
                      <td>{r.variance_pct === null ? "—" : `${r.variance_pct}%`}</td>
                      <td>{r.overrun ? "تجاوز" : "ضمن المخطط"}</td>
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <strong>الإجمالي</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.data.totals.budgeted)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.data.totals.actual)}</strong>
                    </td>
                    <td>
                      <strong>{fmtMoney(report.data.totals.variance)}</strong>
                    </td>
                    <td colSpan={2}>—</td>
                  </tr>
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
