// موازنات الشركة: مبلغ مخطط لكل حساب ولكل شهر من السنة المالية.
// الأشهر 1..12 أشهر السنة المالية (الشهر 1 = أول شهر في السنة المالية).
// الموازنة رقابة قبل الترحيل: قيد يجعل مصروفًا يتجاوز موازنة شهره يرفضه
// الخادم (409) حتى تأكيد صريح، ثم يُرحَّل ويُسجَّل ويُبلَّغ. التقرير يفصل
// المصروفات عن الإيرادات، والصافي = إيرادات − مصروفات.
//
// شاشتان (معيار الفصل بين القائمة والفورم — docs/ui-table-standard-ar.md):
//   /budgets       القائمة: فلاتر السنة + تقرير «مخطط مقابل فعلي».
//   /budgets/grid  الفورم: شبكة الإدخال (12 شهرًا لكل حساب) والحفظ.
// السنة المالية المختارة في المسار (`?fy=`) حتى تبقى عند التنقل بين الشاشتين.
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useSearchParams } from "react-router-dom";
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
import { ReportToolbar } from "../../components/ReportToolbar";
import { fmtDateDMY } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { TablePrintPreview } from "../../components/TablePrint";

interface BudgetPlanState {
  status: string;
  status_ar: string;
  approved_version: number;
  approved_by: string | null;
  approved_at: string | null;
  revision_reason: string;
  governing: string;
  locked: boolean;
}

interface BudgetRow {
  account_code: string;
  account_name: string;
  kind: string;
  section: string;
  scope?: string;
  branch?: number;
  branch_name?: string;
  cost_center?: number;
  cost_center_name?: string;
  cap_only?: boolean;
  comparable?: boolean;
  has_budget: boolean;
  budgeted: string;
  actual: string;
  /**
   * null = المقارنة ملغاة (تقرير فرع: الموازنة على مستوى الشركة)، فتُعرض
   * «—» ولا تُحسب صفرًا ولا تجاوزًا.
   */
  variance: string | null;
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
  /** نطاق التقرير: company أو branch (والموازنة company دائمًا). */
  scope?: string;
  budget_scope?: string;
  /** هل الانحراف قابل للمقارنة أصلًا؟ false لتقرير الفرع. */
  comparable?: boolean;
  /** شرح عربي يوضح سبب إلغاء المقارنة — يُعرض كما هو من الخادم. */
  scope_note?: string | null;
  budget_plan?: BudgetPlanState;
  net_note_ar?: string;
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
  // انحراف ملغى (null): لا «ضمن المخطط» ولا «تجاوز» — الحالة غير قابلة
  // للمقارنة، والحالة تأتي من الخادم لا تُحسب هنا.
  if (row.variance == null) return "—";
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

const FY_MONTHS = Array.from({ length: 12 }, (_, i) => i + 1);

function monthLabel(fy: FiscalYear, month: number): string {
  const start = new Date(`${fy.start_date}T00:00:00`);
  const d = new Date(start.getFullYear(), start.getMonth() + month - 1, 1);
  return `${MONTH_NAMES[d.getMonth()]} ${d.getFullYear()}`;
}

/** فترة السنة المالية بصيغة العرض الموحّدة DD/MM/YYYY. */
function fyRangeLabel(fy: FiscalYear): string {
  return `من ${fmtDateDMY(fy.start_date)} إلى ${fmtDateDMY(fy.end_date)}`;
}

export function BudgetsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("budgets:manage") && hasPerm("core:branch_all");
  const canApprove = hasPerm("budgets:approve") && hasPerm("core:branch_all");
  const companyId = companyIdOf(user);

  // الشاشتان منفصلتان: القائمة/التقرير وشبكة الإدخال.
  const isGrid = Boolean(useMatch("/budgets/grid"));
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  // السنة المالية في المسار: التنقل بين الشاشتين لا يفقد الاختيار.
  const fyId = params.get("fy") ?? "";

  const [upToMonth, setUpToMonth] = useState("");
  const [accountId, setAccountId] = useState("");
  // حالة الشبكة لكل سنة مالية على حدة (دفعة ٤): تغيير ?fy= من رابط أو
  // زر رجوع كان يُبقي مبالغ السنة السابقة في الحالة فتُحفظ في السنة
  // الجديدة. الآن كل سنة تحمل تعديلاتها وحدها، والرجوع لها يجدها كما هي.
  const [amountsByYear, setAmountsByYear] = useState<Record<string, Record<string, string>>>({});
  const amounts = amountsByYear[fyId] ?? {};
  const setAmounts = (
    updater: Record<string, string> | ((prev: Record<string, string>) => Record<string, string>),
  ) =>
    setAmountsByYear((prev) => ({
      ...prev,
      [fyId]: typeof updater === "function" ? updater(prev[fyId] ?? {}) : updater,
    }));
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  // صفوف محلية لحسابات أُضيفت ولم تُحفظ بعد — لكل سنة أيضًا.
  type LocalRow = { account: number; months: Record<number, string> };
  const [localRowsByYear, setLocalRowsByYear] = useState<Record<string, LocalRow[]>>({});
  const localRows = localRowsByYear[fyId] ?? [];
  const setLocalRows = (updater: LocalRow[] | ((prev: LocalRow[]) => LocalRow[])) =>
    setLocalRowsByYear((prev) => ({
      ...prev,
      [fyId]: typeof updater === "function" ? updater(prev[fyId] ?? []) : updater,
    }));

  // تعديلات غير محفوظة على الشبكة: مبالغ مكتوبة أو حسابات مضافة.
  const hasUnsavedEdits = Object.keys(amounts).length > 0 || localRows.length > 0;

  // تبديل السنة المالية: تعديلات كل سنة محفوظة في حالتها وحدها، فالتبديل
  // لا يلغيها ولا ينقلها لسنة أخرى — الحفظ يكتب في سنة الشاشة المعروضة فقط.
  const changeYear = (value: string) => {
    if (value === fyId) return;
    setFormError(null);
    const next = new URLSearchParams(params);
    if (value) next.set("fy", value);
    else next.delete("fy");
    setParams(next, { replace: true });
  };

  const meta = useLoad(async () => {
    const [years, accounts] = await Promise.all([
      apiGet<FiscalYear[]>(`/core/fiscal-years/?company=${companyId}`),
      apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    ]);
    return { years, accounts };
  }, [companyId]);

  const fy = meta.data?.years.find((y) => String(y.id) === fyId) ?? null;

  // سنة مالية افتراضية: بلا ?fy= كانت الشاشة تفتح فارغة رغم وجود سنة مالية
  // (يُظن أن لا موازنة). تُختار السنة الجارية تلقائيًا، وإلا أحدث سنة.
  useEffect(() => {
    if (fyId) return;
    const years = meta.data?.years ?? [];
    if (!years.length) return;
    const thisYear = new Date().getFullYear();
    const current = years.find((y) => Number(String(y.start_date).slice(0, 4)) === thisYear);
    const pick = current ?? [...years].sort((a, b) => String(b.start_date).localeCompare(String(a.start_date)))[0];
    const next = new URLSearchParams(params);
    next.set("fy", String(pick.id));
    setParams(next, { replace: true });
  }, [fyId, meta.data, params, setParams]);

  // سطور الشبكة تُقرأ في شاشة الإدخال فقط، والتقرير في شاشة القائمة فقط.
  const lines = useLoad<BudgetLine[]>(
    async () =>
      fyId && isGrid
        ? apiGet<BudgetLine[]>(`/budgets/lines/?company=${companyId}&fiscal_year=${fyId}`)
        : [],
    [companyId, fyId, refreshKey, isGrid],
  );
  const report = useLoad<BudgetReport | null>(
    async () =>
      fyId && !isGrid
        ? apiGet<BudgetReport>(
            `/budgets/report/?company=${companyId}&fiscal_year=${fyId}` +
              (upToMonth ? `&month=${upToMonth}` : ""),
          )
        : null,
    [companyId, fyId, upToMonth, refreshKey, isGrid],
  );

  // حالة الاعتماد/القفل (م-1): المعتمدة مقفلة، والمراجعة بسبب وتبقى
  // النسخة المعتمدة حاكمة حتى اعتماد المراجعة.
  const plan = useLoad<BudgetPlanState | null>(
    async () =>
      fyId
        ? apiGet<BudgetPlanState>(`/budgets/plan/?company=${companyId}&fiscal_year=${fyId}`)
        : null,
    [companyId, fyId, refreshKey],
  );
  const planLocked = Boolean(plan.data?.locked);
  const [planBusy, setPlanBusy] = useState(false);
  const approvePlan = async () => {
    if (!fyId) return;
    if (!window.confirm("اعتماد الموازنة وقفلها؟ بعد الاعتماد لا تُعدَّل إلا بمراجعة مرقمة بسبب.")) return;
    setPlanBusy(true);
    setFormError(null);
    try {
      await apiPost("/budgets/plan/approve/", { company: companyId, fiscal_year: Number(fyId) });
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر اعتماد الموازنة");
    } finally {
      setPlanBusy(false);
    }
  };
  const revisePlan = async () => {
    if (!fyId) return;
    const reason = window.prompt("سبب فتح مراجعة على الموازنة المعتمدة (إلزامي):") ?? "";
    if (!reason.trim()) return;
    setPlanBusy(true);
    setFormError(null);
    try {
      await apiPost("/budgets/plan/revise/", {
        company: companyId,
        fiscal_year: Number(fyId),
        reason: reason.trim(),
      });
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر فتح المراجعة");
    } finally {
      setPlanBusy(false);
    }
  };
  const planNote = plan.data ? (
    <p className="muted">
      حالة الموازنة: {plan.data.status_ar}
      {plan.data.approved_version ? ` — النسخة المعتمدة ${plan.data.approved_version}` : ""}
      {plan.data.status === "revising"
        ? ` — مراجعة مفتوحة (${plan.data.revision_reason})، والنسخة المعتمدة ما زالت حاكمة حتى اعتماد المراجعة.`
        : ""}
      {planLocked ? " — التعديل مقفل حتى فتح مراجعة." : ""}
    </p>
  ) : null;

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

  // نافذة الأشهر المعروضة في الشبكة: ٤ أشهر في المرة بدل ١٢ عمودًا.
  // الشاشة 1024 تعطي ~666px للجدول؛ ١٢ شهرًا + الحساب + الإجمالي = 1904px
  // تمرير أفقي. الشبكة بطبيعتها عريضة، فالحل تقليل الأعمدة الظاهرة مع
  // تنقّل بين الأشهر — والبيانات والحفظ كما هي لكل السنة.
  const GRID_WINDOW = 4;
  const [windowStart, setWindowStart] = useState(1);
  const visibleMonths = FY_MONTHS.slice(windowStart - 1, windowStart - 1 + GRID_WINDOW);

  const setAmount = (account: number, month: number, value: string) => {
    setAmounts((a) => ({ ...a, [`${account}:${month}`]: value }));
  };

  const getAmount = (account: number, month: number): string => {
    const key = `${account}:${month}`;
    if (key in amounts) return amounts[key];
    return grouped.find((g) => g.account.account === account)?.months[month] ?? "";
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

  const saveGrid = async (e: FormEvent) => {
    e.preventDefault();
    if (!fyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const payload: { account: number; month: number; amount: string }[] = [];
      for (const g of allRows) {
        for (const m of FY_MONTHS) {
          const v = getAmount(g.account.account, m);
          if (v !== "") payload.push({ account: g.account.account, month: m, amount: v });
          // مسح خلية كان يُسقطها من الطلب فلا تُحذف من الخادم؛ نرسل صفرًا
          // للخلايا التي مسحها المستخدم صراحة (الخادم يحذف بالصفر).
          else if (`${g.account.account}:${m}` in amounts) {
            payload.push({ account: g.account.account, month: m, amount: "0" });
          }
        }
      }
      if (payload.length === 0) {
        setFormError("لا توجد مبالغ للحفظ.");
        setSaving(false);
        return;
      }
      if (
        !window.confirm(
          `حفظ ${payload.length} خلية في موازنة ${fy ? fy.name : "السنة المختارة"}؟ الحفظ يستبدل الأرقام المحفوظة لهذه الخلايا في هذه السنة وحدها، والمبلغ صفر يحذف سطر الشهر.`,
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
      // بعد الحفظ نرجع للقائمة (التقرير) على نفس السنة المالية.
      navigate(`/budgets?fy=${fyId}`);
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

  const years = meta.data?.years ?? [];
  const accounts = meta.data?.accounts ?? [];

  const yearField = (
    <label className="field">
      <span>السنة المالية</span>
      <select value={fyId} onChange={(e) => changeYear(e.target.value)}>
        <option value="">اختر سنة مالية…</option>
        {years.map((y) => (
          <option key={y.id} value={y.id}>
            {y.name}
          </option>
        ))}
      </select>
    </label>
  );

  // ---------- شاشة الإدخال: شبكة الموازنة ----------
  if (isGrid) {
    return (
      <div>
        <PageHeader
          title="تعديل شبكة الموازنة"
          subtitle="مبلغ مخطط لكل حساب ولكل شهر من السنة المالية — بعد الحفظ ترجع لشاشة المخطط مقابل الفعلي"
        />
        <div style={{ marginBottom: "0.75rem" }}>
          <Link
            className="btn btn-outline-secondary"
            to={fyId ? `/budgets?fy=${fyId}` : "/budgets"}
          >
            ← رجوع للقائمة
          </Link>
        </div>
        <Card title="السنة المالية">
          <div className="form-grid">{yearField}</div>
          {fy && <p className="muted">فترة السنة: {fyRangeLabel(fy)}</p>}
          {planNote}
          {hasUnsavedEdits && (
            <p className="muted">فيه تعديلات غير محفوظة على موازنة هذه السنة — تبقى محفوظة لها وحدها حتى تحفظها.</p>
          )}
          {formError && <ErrorBox message={formError} />}
        </Card>
        {fy && (
          <Card title="شبكة الموازنة — مبلغ مخطط لكل شهر">
            {lines.loading ? (
              <Loading />
            ) : lines.error ? (
              <ErrorBox message={lines.error} />
            ) : (
              <form onSubmit={saveGrid}>
                <div className="form-grid">
                  <label className="field">
                    <span>إضافة حساب للشبكة</span>
                    <select
                      value={accountId}
                      onChange={(e) => setAccountId(e.target.value)}
                      disabled={!canManage || planLocked}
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
                    <Button variant="primary" type="button" onClick={addAccount} disabled={!canManage || planLocked || !accountId}>
                      إضافة
                    </Button>
                  </div>
                </div>
                {allRows.length === 0 ? (
                  <EmptyState title="لا توجد سطور موازنة بعد — أضف حسابًا من القائمة أعلاه." />
                ) : (
                  <div className="table-wrap">
                    <table className="table sticky-first grid-months">
                      <thead>
                        <tr>
                          <th>الحساب</th>
                          {visibleMonths.map((m) => (
                            <th key={m}>{monthLabel(fy, m)}</th>
                          ))}
                          <th className="num">إجمالي السنة</th>
                        </tr>
                      </thead>
                      <tbody>
                        {allRows.map((g) => (
                          <tr key={g.account.account}>
                            <td className="name" style={{ maxWidth: "11rem" }}>
                              {g.account.account_code} — {g.account.account_name}
                            </td>
                            {visibleMonths.map((m) => (
                              <td key={m} className="num">
                                <input
                                  type="number"
                                  min="0"
                                  step="0.01"
                                  style={{ width: "4.25rem", paddingInline: "0.3rem", textAlign: "center" }}
                                  value={getAmount(g.account.account, m)}
                                  onChange={(e) =>
                                    setAmount(g.account.account, m, e.target.value)
                                  }
                                  disabled={!canManage || planLocked}
                                />
                              </td>
                            ))}
                            <td className="num">
                              {fmtMoney(
                                FY_MONTHS.reduce(
                                  (s, m) => s + Number(getAmount(g.account.account, m) || 0),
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
                <div className="form-actions" style={{ justifyContent: "flex-start", gap: "0.5rem" }}>
                  <Button
                    plain
                    type="button"
                    className="btn btn-sm btn-outline-secondary"
                    disabled={windowStart <= 1}
                    onClick={() => setWindowStart(Math.max(1, windowStart - GRID_WINDOW))}
                  >
                    ‹ الأشهر السابقة
                  </Button>
                  <span className="muted small">
                    الأشهر {windowStart}–{Math.min(12, windowStart + GRID_WINDOW - 1)} من ١٢
                  </span>
                  <Button
                    plain
                    type="button"
                    className="btn btn-sm btn-outline-secondary"
                    disabled={windowStart + GRID_WINDOW > 12}
                    onClick={() => setWindowStart(Math.min(12 - GRID_WINDOW + 1, windowStart + GRID_WINDOW))}
                  >
                    الأشهر التالية ›
                  </Button>
                </div>
                <p className="muted">
                  الشبكة تعرض ٤ أشهر في المرة (تنقّل بالأزرار فوق) — عمود الحساب
                  ثابت، وعمود «إجمالي السنة» يجمع الاثني عشر شهرًا كلها.
                </p>
                {formError && <ErrorBox message={formError} />}
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={!canManage || planLocked || saving}>
                    {saving ? "جارٍ الحفظ…" : "حفظ الموازنة"}
                  </Button>
                  <Link
                    className="btn btn-outline-secondary"
                    to={fyId ? `/budgets?fy=${fyId}` : "/budgets"}
                  >
                    رجوع للقائمة
                  </Link>
                </div>
                <p className="muted">
                  مبلغ صفر في شهر يحذف سطر ذلك الشهر. الأشهر أرقام السنة المالية
                  (الشهر 1 = {monthLabel(fy, 1)}).
                </p>
              </form>
            )}
          </Card>
        )}
      </div>
    );
  }

  // ---------- شاشة القائمة: مخطط مقابل فعلي ----------
  // حاوية الجداول المعروضة: ورقة الطباعة تنسخها كما هي ببنودها.
  const printRef = useRef<HTMLDivElement>(null);
  const [showPrint, setShowPrint] = useState(false);
  return (
    <>
    <div ref={printRef}>
      <PageHeader
        title="موازنات الشركة"
        subtitle="مبلغ مخطط لكل حساب ولكل شهر من السنة المالية — ترحيل يتجاوز موازنة شهره يوقف حتى تأكيد صريح"
      />
      <Card title="السنة المالية">
        <div className="form-grid">
          {yearField}
          <label className="field">
            <span>حتى الشهر (اختياري — للتقرير)</span>
            <select value={upToMonth} onChange={(e) => setUpToMonth(e.target.value)}>
              <option value="">كل السنة</option>
              {fy &&
                FY_MONTHS.map((m) => (
                  <option key={m} value={m}>
                    {monthLabel(fy, m)}
                  </option>
                ))}
            </select>
          </label>
        </div>
        {fy && <p className="muted">فترة السنة: {fyRangeLabel(fy)}</p>}
        {planNote}
        {formError && <ErrorBox message={formError} />}
        <div className="form-actions">
          {canManage && (
            <Link
              className="btn btn-primary"
              to={fyId ? `/budgets/grid?fy=${fyId}` : "/budgets/grid"}
            >
              {planLocked ? "عرض شبكة الموازنة (مقفلة)" : "تعديل شبكة الموازنة"}
            </Link>
          )}
          {canApprove && fy && !planLocked && (
            <Button variant="primary" type="button" onClick={approvePlan} disabled={planBusy}>
              {plan.data?.status === "revising" ? "اعتماد المراجعة وقفلها" : "اعتماد الموازنة وقفلها"}
            </Button>
          )}
          {canApprove && fy && planLocked && (
            <Button variant="primary" type="button" onClick={revisePlan} disabled={planBusy}>
              فتح مراجعة بسبب
            </Button>
          )}
        </div>
      </Card>
      {fy && (
        <Card title="مخطط مقابل فعلي">
          <ReportToolbar
            path="/budgets/report/"
            query={`company=${companyId}&fiscal_year=${fyId}${upToMonth ? `&month=${upToMonth}` : ""}`}
            disabled={!report.data}
          onPrint={() => setShowPrint(true)}
          />
          {report.loading ? (
            <Loading />
          ) : report.error ? (
            <ErrorBox message={report.error} />
          ) : !report.data || report.data.rows.length === 0 ? (
            <EmptyState title="لا توجد سطور موازنة لهذه السنة." />
          ) : (
            <>
              <p className="muted">
                الفترة: من {fmtDateDMY(report.data.date_from)} إلى{" "}
                {fmtDateDMY(report.data.date_to)}
                {report.data.up_to_month
                  ? ` — حتى الشهر ${report.data.up_to_month}`
                  : ""}
              </p>
              {report.data.scope_note ? (
                <div className="alert alert-info" role="note">
                  {report.data.scope_note}
                </div>
              ) : null}
              {report.data.net_note_ar ? <p className="muted">{report.data.net_note_ar}</p> : null}
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الحساب</th>
                      <th className="num">المخطط</th>
                      <th className="num">الفعلي</th>
                      <th className="num">الانحراف</th>
                      <th className="num">الانحراف %</th>
                      <th>الحالة</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.data.rows.map((r) => (
                      <tr
                        key={`${r.account_code}:${r.branch ?? ""}:${r.cost_center ?? ""}`}
                        className={r.unfavorable ? "row-danger" : undefined}
                      >
                        <td>
                          {r.account_code} — {r.account_name}
                          {r.branch_name ? ` — فرع ${r.branch_name}` : ""}
                          {r.cost_center_name ? ` — مركز ${r.cost_center_name}` : ""}
                          {r.cap_only ? " — سقف شركة" : ""}
                        </td>
                        <td className="num">{fmtMoney(r.budgeted)}</td>
                        <td className="num">{fmtMoney(r.actual)}</td>
                        <td className="num">
                          {/* null = مقارنة ملغاة: «—» لا 0.00 */}
                          {r.variance == null ? "—" : fmtMoney(r.variance)}
                        </td>
                        <td className="num">
                          {r.variance_pct === null ? "—" : `${r.variance_pct}%`}
                        </td>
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
                          <td className="num">
                            <strong>{fmtMoney(t?.budgeted ?? "0")}</strong>
                          </td>
                          <td className="num">
                            <strong>{fmtMoney(t?.actual ?? "0")}</strong>
                          </td>
                          <td className="num">
                            <strong>
                              {t?.variance == null ? "—" : fmtMoney(t.variance)}
                            </strong>
                          </td>
                          <td className="num">—</td>
                          <td>—</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </Card>
      )}
    </div>
      {showPrint && (
        <TablePrintPreview
          source={printRef}
          docType="budgets_report"
          title="الموازنة: مخطط مقابل فعلي"
          onClose={() => setShowPrint(false)}
        />
      )}
    </>
  );
}
