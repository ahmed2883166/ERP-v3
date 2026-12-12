// موازنات الشركة: مبلغ مخطط لكل حساب ولكل شهر من السنة المالية.
// الأشهر 1..12 أشهر السنة المالية (الشهر 1 = أول شهر في السنة المالية).
// الموازنة رقابة قبل الترحيل: قيد يجعل مصروفًا يتجاوز موازنة شهره يرفضه
// الخادم (409) حتى تأكيد صريح، ثم يُرحَّل ويُسجَّل ويُبلَّغ. التقرير يفصل
// المصروفات عن الإيرادات، والصافي = إيرادات − مصروفات.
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
import { ReportExport } from "../../components/ReportExport";

interface BudgetRow {
  account_code: string;
  account_name: string;
  kind: string;
  section: string;
  has_budget: boolean;
  budgeted: string;
  actual: string;
  variance: string;
  variance_pct: string | null;
  /** الفعلي أكبر من المخطط حرفيًا (للإيراد: فوق المستهدف، وليس سيئًا). */
  overrun: boolean;
  /** الانحراف في الاتجاه السيئ حسب طبيعة الحساب (مصروف فوق المخطط أو إيراد دونه). */
  unfavorable: boolean;
}

interface BudgetSectionTotals {
  budgeted: string;
  actual: string;
  variance: string;
}

interface BudgetReport {
  fiscal_year: string;
  up_to_month: number | null;
  date_from: string;
  date_to: string;
  rows: BudgetRow[];
  totals: Record<string, BudgetSectionTotals>;
}

// أقسام الإجمالي: المصروفات والإيرادات والصافي دائمًا، وأي طبيعة حساب
// أخرى (أصل/خصم/حقوق ملكية) فقط عند وجود سطور موازنة لها.
const TOTAL_SECTIONS: { key: string; label: string; always: boolean }[] = [
  { key: "expense", label: "إجمالي المصروفات", always: true },
  { key: "revenue", label: "إجمالي الإيرادات", always: true },
  { key: "net", label: "الصافي (إيرادات − مصروفات)", always: true },
  { key: "asset", label: "إجمالي الأصول", always: false },
  { key: "liability", label: "إجمالي الخصوم", always: false },
  { key: "equity", label: "إجمالي حقوق الملكية", always: false },
];

function isZeroSection(t: BudgetSectionTotals | undefined): boolean {
  if (!t) return true;
  return Number(t.budgeted) === 0 && Number(t.actual) === 0;
}

function statusLabel(row: BudgetRow): string {
  if (!row.has_budget) return "بلا موازنة";
  if (!row.unfavorable) return "ضمن المخطط";
  return row.kind === "revenue" ? "دون المستهدف" : "تجاوز";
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

  // تعديلات غير محفوظة على الشبكة: مبالغ مكتوبة أو حسابات مضافة.
  const hasUnsavedEdits = Object.keys(amounts).length > 0 || localRows.length > 0;

  // تبديل السنة المالية: الشبكة المعروضة للسنة الجديدة، فما لم يُحفظ من
  // تعديلات السنة الحالية يخص سنة أخرى ولا يجوز أن يبقى في الحالة — كان
  // يبقى فيُحفظ في السنة الجديدة (مبلغ سنة يُكتب في سنة). التبديل
  // بتعديلات غير محفوظة يسأل أولًا، والرفض يُبقي السنة الحالية.
  const changeYear = (value: string) => {
    if (value === fyId) return;
    if (
      hasUnsavedEdits &&
      !window.confirm("فيه تعديلات على الشبكة لم تُحفظ — التبديل يلغيها. أكمل؟")
    ) {
      return;
    }
    setAmounts({});
    setLocalRows([]);
    setFormError(null);
    setFyId(value);
  };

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
      if (payload.length === 0) {
        setFormError("لا توجد مبالغ للحفظ.");
        setSaving(false);
        return;
      }
      if (
        !window.confirm(
          `حفظ ${payload.length} خلية موازنة؟ الحفظ يستبدل الأرقام المحفوظة لهذه الخلايا، والمبلغ صفر يحذف سطر الشهر.`,
        )
      ) {
        setSaving(false);
        return;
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
        subtitle="مبلغ مخطط لكل حساب ولكل شهر من السنة المالية — ترحيل يتجاوز موازنة شهره يوقف حتى تأكيد صريح"
      />
      <div className="form-actions">
        <ReportExport
          path="/budgets/report/"
          query={`company=${companyId}&fiscal_year=${fyId}${upToMonth ? `&month=${upToMonth}` : ""}`}
          disabled={!report.data}
        />
      </div>
      <Card title="السنة المالية">
        <div className="form-grid">
          <label className="field">
            <span>السنة المالية</span>
            <select value={fyId} onChange={(e) => changeYear(e.target.value)}>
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
                    <tr key={r.account_code} className={r.unfavorable ? "row-danger" : undefined}>
                      <td>
                        {r.account_code} — {r.account_name}
                      </td>
                      <td>{fmtMoney(r.budgeted)}</td>
                      <td>{fmtMoney(r.actual)}</td>
                      <td>{fmtMoney(r.variance)}</td>
                      <td>{r.variance_pct === null ? "—" : `${r.variance_pct}%`}</td>
                      <td>{statusLabel(r)}</td>
                    </tr>
                  ))}
                  {TOTAL_SECTIONS.filter(
                    (s) => s.always || !isZeroSection(report.data?.totals[s.key]),
                  ).map((s) => {
                    const t = report.data?.totals[s.key];
                    return (
                      <tr key={s.key}>
                        <td>
                          <strong>{s.label}</strong>
                        </td>
                        <td>
                          <strong>{fmtMoney(t?.budgeted ?? "0")}</strong>
                        </td>
                        <td>
                          <strong>{fmtMoney(t?.actual ?? "0")}</strong>
                        </td>
                        <td>
                          <strong>{fmtMoney(t?.variance ?? "0")}</strong>
                        </td>
                        <td colSpan={2}>—</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
