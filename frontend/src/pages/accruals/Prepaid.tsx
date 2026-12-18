import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  accrualsApi,
  apiGet,
  companyIdOf,
  fmtMoney,
  type Account,
  type AmortizationScheduleRow,
  type Prepayment,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import {
  LedgerAccountField,
  UnusedSubAccountsNotice,
  useLedgerTree,
} from "../../components/LedgerTreeAccount";
import { todayISO } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { RowActions } from "../../components/RowActions";

const STATUS_LABELS: Record<string, string> = {
  ACTIVE: "نشط",
  COMPLETED: "مكتمل",
  REVERSED: "معكوس",
};

function today(): string {
  return todayISO();
}

function monthName(year: number, month: number): string {
  return `${year}/${String(month).padStart(2, "0")}`;
}

export default function PrepaidPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("accruals:create");
  const canPost = hasPerm("accruals:post");
  const canReverse = hasPerm("accruals:reverse");
  const companyId = companyIdOf(user);

  const [filterStatus, setFilterStatus] = useState("");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [formError, setFormError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // شاشتان: قائمة المصروفات المقدمة ومسار تسجيل مصروف مقدم.
  const isNew = Boolean(useMatch("/prepaid/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);

  const [description, setDescription] = useState("");
  const [expenseAccount, setExpenseAccount] = useState("");
  const [totalAmount, setTotalAmount] = useState("");
  const [months, setMonths] = useState("12");
  const [startMonth, setStartMonth] = useState(() => today().slice(0, 7) + "-01");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [recordDate, setRecordDate] = useState(today());
  // حساب الدليل (الأصل) — فارغ = الجذر 1300.
  const [ledgerAccount, setLedgerAccount] = useState("");
  const [filterAccount, setFilterAccount] = useState("");

  const [runYear, setRunYear] = useState(() => new Date().getFullYear());
  const [runMonth, setRunMonth] = useState(() => new Date().getMonth() + 1);
  const [running, setRunning] = useState(false);

  const [scheduleId, setScheduleId] = useState<number | null>(null);
  const [schedule, setSchedule] = useState<AmortizationScheduleRow[] | null>(null);

  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const ledgerTree = useLedgerTree(companyId, "1300");
  const prepaymentsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (filterStatus) q.set("status", filterStatus);
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (filterAccount) q.set("ledger_account", filterAccount);
    return `/accruals/prepayments/?${q.toString()}`;
  };
  const prepayments = useLoad<Prepayment[]>(
    () => apiGet<Prepayment[]>(prepaymentsQuery()),
    [companyId, filterStatus, debouncedSearch, filterAccount],
  );

  const expenseAccounts = (glAccounts.data ?? []).filter(
    (a) => a.kind === "expense",
  );

  const refresh = async () => {
    prepayments.setData(await apiGet<Prepayment[]>(prepaymentsQuery()));
  };

  const submitRecord = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      const data = await accrualsApi.prepayments.create({
        expense_account: Number(expenseAccount),
        total_amount: totalAmount,
        months: Number(months),
        start_month: startMonth,
        description,
        treasury_account: Number(treasuryAccount),
        record_date: recordDate,
        ledger_account: ledgerAccount ? Number(ledgerAccount) : null,
      });
      setSuccess(
        `تم تسجيل المصروف المقدم (مدين ${data.ledger_account_code ?? "1300"} / دائن الخزينة) — القسط الشهري ${fmtMoney(data.monthly_amount)}.`,
      );
      setDescription("");
      setTotalAmount("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/prepaid");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر تسجيل المصروف المقدم");
    } finally {
      setSaving(false);
    }
  };

  const runAmortizationMonth = async () => {
    setFormError(null);
    setSuccess(null);
    setRunning(true);
    try {
      const res = await accrualsApi.runAmortization({ year: runYear, month: runMonth });
      setSuccess(
        `استهلاك ${monthName(runYear, runMonth)}: تم ${res.posted.length}` +
          (res.skipped.length ? `، وتخطي ${res.skipped.length}` : "") +
          (res.errors.length ? `، وأخطاء ${res.errors.length}` : "") +
          ".",
      );
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر تشغيل الاستهلاك");
    } finally {
      setRunning(false);
    }
  };

  const amortizeOne = async (id: number, year: number, month: number) => {
    setFormError(null);
    try {
      await accrualsApi.prepayments.amortize(id, { year, month });
      setSuccess(`تم استهلاك شهر ${monthName(year, month)} (مدين المصروف / دائن 1300).`);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر الاستهلاك");
    }
  };

  const reverseAmortization = async (id: number) => {
    if (!window.confirm("عكس هذا القسط؟ سيصبح الشهر قابلًا للاستهلاك من جديد.")) return;
    setFormError(null);
    try {
      await accrualsApi.amortizations.reverse(id);
      setSuccess("تم عكس القسط.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر عكس القسط");
    }
  };

  const reversePrepayment = async (id: number) => {
    if (!window.confirm("عكس تسجيل هذا المصروف المقدم؟")) return;
    setFormError(null);
    try {
      await accrualsApi.prepayments.reverse(id);
      setSuccess("تم عكس المصروف المقدم.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر العكس");
    }
  };

  const loadSchedule = async (id: number) => {
    setFormError(null);
    try {
      const res = await accrualsApi.prepayments.schedule(id);
      setScheduleId(id);
      setSchedule(res.schedule);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر تحميل الجدول");
    }
  };

  /** الشهر التالي الذي لم يُستهلك بعد، حسب جدول الاستهلاك. */
  const nextMonth = (p: Prepayment): { year: number; month: number } | null => {
    const start = new Date(p.start_month);
    const y = start.getFullYear();
    const m = start.getMonth();
    const done = new Set(
      p.amortizations.filter((a) => a.status === "POSTED").map((a) => `${a.year}-${a.month}`),
    );
    for (let i = 0; i < p.months; i++) {
      const d = new Date(y, m + i, 1);
      const key = `${d.getFullYear()}-${d.getMonth() + 1}`;
      if (!done.has(key)) return { year: d.getFullYear(), month: d.getMonth() + 1 };
    }
    return null;
  };

  const scheduleTarget = prepayments.data?.find((p) => p.id === scheduleId);

  if (prepayments.loading) return <Loading />;
  return (
    <div>
      <PageHeader
        title={isNew ? "تسجيل مصروف مقدم" : "المصروفات المقدمة"}
        subtitle={
          isNew
            ? "دفع مقدم يُستهلك شهريًا بالقسط الثابت"
            : "دفع مقدم (1300) ثم استهلاك شهري بالقسط الثابت (مدين المصروف / دائن 1300) — والشهر لا يُستهلك مرتين"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/prepaid">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={formError} />
      {success && <div className="alert-success">{success}</div>}

      {isNew && canCreate && (
        <Card title="بيانات المصروف المقدم">
          <form onSubmit={submitRecord} className="form-grid">
            <label>
              البيان
              <input type="text" value={description}
                onChange={(e) => setDescription(e.target.value)} required />
            </label>
            <label>
              حساب المصروف
              <select value={expenseAccount} onChange={(e) => setExpenseAccount(e.target.value)} required>
                <option value="">اختر…</option>
                {expenseAccounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} — {a.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label>
              المبلغ الإجمالي
              <input type="number" min="0" step="0.01" value={totalAmount}
                onChange={(e) => setTotalAmount(e.target.value)} required />
            </label>
            <label>
              عدد الأشهر
              <input type="number" min="1" max="120" value={months}
                onChange={(e) => setMonths(e.target.value)} required />
            </label>
            <label>
              شهر البدء
              <DateInput value={startMonth} onChange={setStartMonth} required />
            </label>
            <label>
              من حساب الخزينة
              <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                <option value="">اختر…</option>
                {(treasuryAccounts.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} — {fmtMoney(t.current_balance)}
                  </option>
                ))}
              </select>
            </label>
            <LedgerAccountField
              label="حساب الدليل (الأصل)"
              value={ledgerAccount}
              onChange={setLedgerAccount}
              accounts={ledgerTree.data ?? []}
              hint="الحساب اللي المقدمة هتترحّل عليه — فارغ = الجذر."
            />
            <label>
              تاريخ التسجيل
              <DateInput value={recordDate} onChange={setRecordDate} required />
            </label>
            <div className="form-actions">
              <Button plain type="submit" disabled={saving}>
                {saving ? "جارٍ التسجيل…" : "تسجيل المصروف المقدم"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/prepaid">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      {canPost && (
        <Card title="تشغيل استهلاك شهر (كل المصروفات النشطة)">
          <div className="form-grid">
            <label>
              السنة
              <input type="number" value={runYear}
                onChange={(e) => setRunYear(Number(e.target.value))} />
            </label>
            <label>
              الشهر
              <input type="number" min="1" max="12" value={runMonth}
                onChange={(e) => setRunMonth(Number(e.target.value))} />
            </label>
            <Button plain type="button" onClick={runAmortizationMonth} disabled={running}>
              {running ? "جارٍ التشغيل…" : `تشغيل استهلاك ${monthName(runYear, runMonth)}`}
            </Button>
          </div>
        </Card>
      )}

      <Card title="المصروفات المقدمة">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/prepaid/new">+ مصروف مقدم جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث في البيان أو حساب المصروف…"
          statusOptions={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))}
          status={filterStatus}
          onStatusChange={setFilterStatus}
          count={(prepayments.data ?? []).length}
          onClear={() => {
            setSearch("");
            setFilterStatus("");
            setFilterAccount("");
          }}
        />
        <div className="form-grid" style={{ marginBottom: "0.75rem" }}>
          <LedgerAccountField
            label="فلتر حساب الدليل"
            value={filterAccount}
            onChange={setFilterAccount}
            accounts={ledgerTree.data ?? []}
          />
        </div>
        <UnusedSubAccountsNotice
          accounts={ledgerTree.data ?? []}
          usedIds={(prepayments.data ?? []).map((p) => p.ledger_account)}
        />
        <div className="table-wrap">
        {/* عمود الإجراءات مثبّت مع عمود الحالة (sticky-actions): الجدول أوسع
            من الكارت، فكان زرّا الصف يقعان خارج الحافة على ١٢٨٠/١٣٦٦. */}
        <table className="table sticky-actions">
          <thead>
            <tr>
              <th>البيان</th>
              <th>المصروف</th>
              <th>الدليل</th>
              <th>الإجمالي</th>
              <th>المتبقي</th>
              <th>الحالة</th>
              <th>إجراءات</th>
            </tr>
          </thead>
          <tbody>
            {(prepayments.data ?? []).map((p) => {
              const next = nextMonth(p);
              return (
                <tr key={p.id}>
                  <td title={p.description}>
                    <div style={{ maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {p.description}
                    </div>
                  </td>
                  <td className="cell-clip" title={`${p.expense_account_code} — ${p.expense_account_name}`}>
                    {p.expense_account_code}
                  </td>
                  <td title={`${p.ledger_account_code} — ${p.ledger_account_name}`}>
                    <div style={{ maxWidth: 130, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {p.ledger_account_code} — {p.ledger_account_name}
                    </div>
                  </td>
                  <td className="num">{fmtMoney(p.total_amount)}</td>
                  <td className="num">{fmtMoney(p.remaining_balance)}</td>
                  <td>{STATUS_LABELS[p.status] ?? p.status}</td>
                  <td className="row-actions">
                    <RowActions
                      primary={
                        <Button variant="outline-secondary" size="sm" type="button" onClick={() => loadSchedule(p.id)}>
                          الجدول
                        </Button>
                      }
                    >
                    {canPost && p.status === "ACTIVE" && next && (
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        title={`استهلاك ${monthName(next.year, next.month)}`}
                        aria-label={`استهلاك ${monthName(next.year, next.month)}`}
                        onClick={() => amortizeOne(p.id, next.year, next.month)}
                      >
                        ▶
                      </Button>
                    )}{" "}
                    {canReverse && p.status === "ACTIVE" && p.months_amortized === 0 && (
                      <Button
                        variant="outline-danger"
                        size="sm"
                        type="button"
                        title="عكس المصروف المقدم"
                        aria-label="عكس المصروف المقدم"
                        onClick={() => reversePrepayment(p.id)}
                      >
                        ↺
                      </Button>
                    )}
                    </RowActions>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        </div>
        {(prepayments.data ?? []).length === 0 && <EmptyState title="لا توجد مصروفات مقدمة بعد." />}
      </Card>

      {scheduleTarget && schedule && (
        <Card title={`جدول استهلاك «${scheduleTarget.description}» — القسط ${fmtMoney(scheduleTarget.monthly_amount)} × ${scheduleTarget.months_amortized}/${scheduleTarget.months} شهر — المتبقي ${fmtMoney(scheduleTarget.remaining_balance)}`}>
          <table className="table">
            <thead>
              <tr>
                <th>الشهر</th>
                <th>المبلغ</th>
                <th>الحالة</th>
                <th>إجراءات</th>
              </tr>
            </thead>
            <tbody>
              {schedule.map((row) => {
                const posted = scheduleTarget.amortizations.find(
                  (a) => a.year === row.year && a.month === row.month && a.status === "POSTED",
                );
                return (
                  <tr key={`${row.year}-${row.month}`}>
                    <td>{monthName(row.year, row.month)}</td>
                    <td className="num">{fmtMoney(Number(row.amount))}</td>
                    <td>{row.amortized ? "مُستهلك" : "لم يُستهلك"}</td>
                    <td>
                      {canReverse && posted && (
                        <button type="button" className="btn-small btn-danger" onClick={() => reverseAmortization(posted.id)}>
                          عكس القسط
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      )}
        </>
      )}
    </div>
  );
}
