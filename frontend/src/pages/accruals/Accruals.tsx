import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  accrualsApi,
  apiGet,
  companyIdOf,
  fmtMoney,
  type Account,
  type Accrual,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink, LoadError } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import {
  LedgerAccountCell,
  LedgerAccountField,
  UnusedSubAccountsNotice,
  useLedgerTree,
} from "../../components/LedgerTreeAccount";
import { AccrualInstallmentsPanel } from "./AccrualInstallmentsPanel";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";

const STATUS_LABELS: Record<string, string> = {
  OPEN: "مفتوح",
  PARTIALLY_PAID: "مدفوع جزئيًا",
  PAID: "مدفوع بالكامل",
  REVERSED: "معكوس",
};

function today(): string {
  return todayISO();
}

export default function AccrualsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("accruals:create");
  const canPost = hasPerm("accruals:post");
  const canReverse = hasPerm("accruals:reverse");
  const companyId = companyIdOf(user);

  const [filterStatus, setFilterStatus] = useState("");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // شاشتان: قائمة الاستحقاقات ومسار تسجيل استحقاق.
  const isNew = Boolean(useMatch("/accruals/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);

  const [description, setDescription] = useState("");
  const [expenseAccount, setExpenseAccount] = useState("");
  const [amount, setAmount] = useState("");
  const [dueDate, setDueDate] = useState("");
  const [recordDate, setRecordDate] = useState(today());

  const [payId, setPayId] = useState<number | null>(null);
  // كارت القيد المفتوح من عمود «القيد».
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [payAmount, setPayAmount] = useState("");
  const [payTreasury, setPayTreasury] = useState("");
  const [payDate, setPayDate] = useState(today());
  const [paying, setPaying] = useState(false);
  const [scheduleId, setScheduleId] = useState<number | null>(null);
  // حساب الدليل (الالتزام) — فارغ = الجذر 2120 أو الحساب المربوط في الإعدادات.
  const [ledgerAccount, setLedgerAccount] = useState("");
  const [filterAccount, setFilterAccount] = useState("");

  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const ledgerTree = useLedgerTree(companyId, "2120");
  const accrualsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (filterStatus) q.set("status", filterStatus);
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    if (filterAccount) q.set("ledger_account", filterAccount);
    return `/accruals/accruals/?${q.toString()}`;
  };
  const accruals = useLoad<Accrual[]>(
    () => apiGet<Accrual[]>(accrualsQuery()),
    [companyId, filterStatus, debouncedSearch, dateFrom, dateTo, filterAccount],
  );

  const expenseAccounts = (glAccounts.data ?? []).filter(
    (a) => a.kind === "expense",
  );

  const refresh = async () => {
    accruals.setData(await apiGet<Accrual[]>(accrualsQuery()));
  };

  const submitRecord = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      await accrualsApi.accruals.create({
        expense_account: Number(expenseAccount),
        amount,
        description,
        due_date: dueDate,
        record_date: recordDate,
        ledger_account: ledgerAccount ? Number(ledgerAccount) : null,
      });
      setSuccess("تم تسجيل الاستحقاق (مدين المصروف / دائن حساب الالتزام).");
      setDescription("");
      setAmount("");
      setDueDate("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/accruals");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر تسجيل الاستحقاق");
    } finally {
      setSaving(false);
    }
  };

  const submitPay = async (e: FormEvent) => {
    e.preventDefault();
    if (payId === null) return;
    setFormError(null);
    setSuccess(null);
    setPaying(true);
    try {
      await accrualsApi.accruals.pay(payId, {
        treasury_account: Number(payTreasury),
        amount: payAmount,
        payment_date: payDate,
      });
      setSuccess("تم الدفع (مدين 2120 / دائن الخزينة).");
      setPayId(null);
      setPayAmount("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر الدفع");
    } finally {
      setPaying(false);
    }
  };

  const reverseAccrual = async (id: number) => {
    if (!window.confirm("عكس تسجيل هذا الاستحقاق؟")) return;
    setFormError(null);
    try {
      await accrualsApi.accruals.reverse(id);
      setSuccess("تم عكس الاستحقاق.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر العكس");
    }
  };

  const reversePayment = async (id: number) => {
    if (!window.confirm("عكس هذه الدفعة؟ ستُعاد للخزينة.")) return;
    setFormError(null);
    try {
      await accrualsApi.payments.reverse(id);
      setSuccess("تم عكس الدفعة.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر عكس الدفعة");
    }
  };

  const payTarget = accruals.data?.find((a) => a.id === payId);

  if (accruals.loading) return <Loading />;
  // خطأ التحميل كان يُبتلع فتظهر «لا توجد استحقاقات بعد» بدل السبب.
  if (accruals.error)
    return <LoadError error={accruals.error} onRetry={accruals.retry} />;
  return (
    <div>
      <PageHeader
        title={isNew ? "تسجيل مصروف مستحق" : "المصروفات المستحقة"}
        subtitle={
          isNew
            ? "سجّل الاستحقاق — السداد من الخزينة بعد ذلك على دفعات"
            : "تسجيل مصروف مستحق (2120) ثم سداده من الخزينة على دفعات — والدفع فوق المتبقي مرفوض"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/accruals">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={formError} />
      {success && <div className="alert-success">{success}</div>}

      {isNew && canCreate && (
        <Card title="بيانات الاستحقاق">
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
              المبلغ
              <input type="number" min="0" step="0.01" value={amount}
                onChange={(e) => setAmount(e.target.value)} required />
            </label>
            <label>
              تاريخ الاستحقاق
              <DateInput value={dueDate} onChange={setDueDate} required />
            </label>
            <LedgerAccountField
              label="حساب الدليل (الالتزام)"
              value={ledgerAccount}
              onChange={setLedgerAccount}
              accounts={ledgerTree.data ?? []}
              hint="الحساب اللي الاستحقاق هيتقيّد عليه — فارغ = 2120 أو الحساب المربوط في إعدادات المحاسبة."
            />
            <label>
              تاريخ التسجيل
              <DateInput value={recordDate} onChange={setRecordDate} required />
            </label>
            <div className="form-actions">
              <Button type="submit" disabled={saving}>
                {saving ? "جارٍ التسجيل…" : "تسجيل الاستحقاق"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/accruals">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="الاستحقاقات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/accruals/new">+ استحقاق جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث في البيان أو حساب المصروف…"
          statusOptions={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))}
          status={filterStatus}
          onStatusChange={setFilterStatus}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(accruals.data ?? []).length}
          onClear={() => {
            setSearch("");
            setFilterStatus("");
            setDateFrom("");
            setDateTo("");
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
          usedIds={(accruals.data ?? []).map((a) => a.ledger_account)}
        />
        <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>البيان</th>
              <th>المصروف</th>
              <th>الدليل</th>
              <th>المبلغ</th>
              <th>المدفوع</th>
              <th>المتبقي</th>
              <th>الحالة</th>
              {/* عمود الإجراءات بعرض أزراره فقط (1% = أضيق عرض ممكن للمحتوى)،
                  وأعمدة البيانات هى التى تتوزع على عرض الجدول — فلا فراغ فى النص. */}
              <th style={{ width: "1%" }}></th>
            </tr>
          </thead>
          <tbody>
            {(accruals.data ?? []).map((a) => (
              <tr key={a.id}>
                <td className="cell-clip" title={a.description}>
                  {a.description}
                  <div className="muted small">استحقاق {fmtDateDMY(a.due_date)}</div>
                </td>
                <td className="cell-clip" title={`${a.expense_account_code} — ${a.expense_account_name}`}>
                  {a.expense_account_code}
                </td>
                <LedgerAccountCell code={a.ledger_account_code} name={a.ledger_account_name} />
                <td className="num">{fmtMoney(a.amount)}</td>
                <td className="num">{fmtMoney(a.paid_amount)}</td>
                <td className="num">{fmtMoney(a.remaining_balance)}</td>
                <td>
                  {STATUS_LABELS[a.status] ?? a.status}
                  {a.record_journal ? (
                    <div>
                      <JournalInlineLink onClick={() => setJournalFor(a.record_journal ?? null)} />
                    </div>
                  ) : null}
                </td>
                <td className="nowrap" style={{ width: "1%", whiteSpace: "nowrap" }}>
                  {/* «مفيش زحمة»: الإجراءان المستخدمان يوميًا ظاهران (دفع · الأقساط)،
                      والعكس — وهو الأقل استخدامًا والأخطر — داخل «…». */}
                  {/* minWidth: max-content — العمود بعرض أزراره فقط، والأزرار
                      تفضل في سطر واحد بدل ما تلتف وتطول الصف. */}
                  <div style={{ minWidth: "max-content" }}>
                  <RowActions
                    compact
                    primary={
                      <>
                        {canPost && (a.status === "OPEN" || a.status === "PARTIALLY_PAID") && (
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            title="دفع"
                            aria-label="دفع"
                            onClick={() => setPayId(a.id)}
                          >
                            دفع
                          </Button>
                        )}
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          title="الأقساط"
                          aria-label="الأقساط"
                          onClick={() => setScheduleId(a.id)}
                        >
                          ☰
                        </Button>
                      </>
                    }
                  >
                    {canReverse && a.status === "OPEN" && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline-danger"
                        title="عكس الاستحقاق"
                        aria-label="عكس الاستحقاق"
                        onClick={() => reverseAccrual(a.id)}
                      >
                        ↺ عكس الاستحقاق
                      </Button>
                    )}
                  </RowActions>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
        {!accruals.error && (accruals.data ?? []).length === 0 && <EmptyState title="لا توجد استحقاقات بعد." />}
      </Card>

      {scheduleId !== null && accruals.data?.find((a) => a.id === scheduleId) && (
        <AccrualInstallmentsPanel
          accrualId={scheduleId}
          totalAmount={String(accruals.data.find((a) => a.id === scheduleId)!.amount)}
          canEdit={canCreate}
          onDone={refresh}
        />
      )}

      {payTarget && (
        <Card title={`دفع من استحقاق «${payTarget.description}» — المتبقي ${fmtMoney(payTarget.remaining_balance)}`}>
          <form onSubmit={submitPay} className="form-grid">
            <label>
              المبلغ
              <input type="number" min="0" step="0.01" max={Number(payTarget.remaining_balance)}
                value={payAmount} onChange={(e) => setPayAmount(e.target.value)} required />
            </label>
            <label>
              من حساب الخزينة
              <select value={payTreasury} onChange={(e) => setPayTreasury(e.target.value)} required>
                <option value="">اختر…</option>
                {(treasuryAccounts.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} — {fmtMoney(t.current_balance)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              تاريخ الدفع
              <DateInput value={payDate} onChange={setPayDate} required />
            </label>
            <Button type="submit" disabled={paying}>
              {paying ? "جارٍ الدفع…" : "دفع"}
            </Button>
          </form>
          {payTarget.payments.length > 0 && (
            <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>التاريخ</th>
                  <th>المبلغ</th>
                  <th>الحالة</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {payTarget.payments.map((p) => (
                  <tr key={p.id}>
                    <td className="nowrap">{fmtDateDMY(p.payment_date)}</td>
                    <td className="num">{fmtMoney(p.amount)}</td>
                    <td>{p.status === "REVERSED" ? "معكوسة" : "مرحّلة"}</td>
                    <td>
                      {canReverse && p.status !== "REVERSED" && (
                        <Button type="button" size="sm" variant="outline-danger" onClick={() => reversePayment(p.id)}>
                          عكس
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          )}
        </Card>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد إثبات الاستحقاق" onClose={() => setJournalFor(null)} />
      )}
        </>
      )}
    </div>
  );
}
