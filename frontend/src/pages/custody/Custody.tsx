import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  costCentersApi,
  custodyApi,
  fmtMoney,
  hrApi,
  type Account,
  type CostCenter,
  type Custody,
  type CustodySettlement,
  type Employee,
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
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { EmptyState } from "../../components/EmptyState";

const STATUS_LABELS: Record<string, string> = {
  OPEN: "مفتوحة",
  PARTIALLY_SETTLED: "مُسواة جزئيًا",
  CLOSED: "مغلقة",
  REVERSED: "معكوسة",
};

function today(): string {
  return todayISO();
}

interface SettleLineDraft {
  expense_account: string;
  amount: string;
  receipt_ref: string;
  cost_center: string;
}

export default function CustodyPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("custody:create");
  const canPost = hasPerm("custody:post");
  const canReverse = hasPerm("custody:reverse");
  const companyId = companyIdOf(user);

  const [filterStatus, setFilterStatus] = useState("");
  // «إخفاء المعكوس» افتراضيًا (طلب أحمد ٢٨/١٢).
  const [hideReversed, setHideReversed] = useState(true);
  const isReversedRow = (value?: string | null) => String(value ?? "").toUpperCase() === "REVERSED";
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // شاشتان: قائمة العهد ومسار صرف عهدة.
  const isNew = Boolean(useMatch("/custody/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);

  const [employee, setEmployee] = useState("");
  const [amount, setAmount] = useState("");
  const [purpose, setPurpose] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [issueDate, setIssueDate] = useState(today());
  // حساب الدليل (العهدة) — فارغ = الجذر 1160.
  const [ledgerAccount, setLedgerAccount] = useState("");
  const [filterAccount, setFilterAccount] = useState("");

  const [settleId, setSettleId] = useState<number | null>(null);
  // كارت القيد المفتوح من عمود «القيد».
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [settleLines, setSettleLines] = useState<SettleLineDraft[]>([
    { expense_account: "", amount: "", receipt_ref: "", cost_center: "" },
  ]);
  const [returnedAmount, setReturnedAmount] = useState("0");
  // العجز المحمّل على الموظف (1150) — يُقفل العهدة بدل تعليقها، ويحتاج سببًا.
  const [shortageAmount, setShortageAmount] = useState("0");
  const [shortageReason, setShortageReason] = useState("");
  const [settlementDate, setSettlementDate] = useState(today());
  const [settling, setSettling] = useState(false);

  const employees = useLoad<Employee[]>(
    () => hrApi.employees.list(companyId ?? 0),
    [companyId],
  );
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  // مركز التكلفة (بند ٨٧): اختياري في الشاشة، والخادم يفرضه إذا كانت
  // الشركة تعمل بمراكز نشطة وكان حساب المصروف تحليليًا (6xxx).
  const costCenters = useLoad<CostCenter[]>(
    () => costCentersApi.list(companyId ?? 0),
    [companyId],
  );
  const ledgerTree = useLedgerTree(companyId, "1160");
  const custodiesQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (filterStatus) q.set("status", filterStatus);
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    if (filterAccount) q.set("ledger_account", filterAccount);
    return `/custody/custodies/?${q.toString()}`;
  };
  const custodies = useLoad<Custody[]>(
    () => apiGet<Custody[]>(custodiesQuery()),
    [companyId, filterStatus, debouncedSearch, dateFrom, dateTo, filterAccount],
  );

  const expenseAccounts = (glAccounts.data ?? []).filter(
    (a) => a.kind === "expense",
  );

  const refresh = async () => {
    custodies.setData(await apiGet<Custody[]>(custodiesQuery()));
  };

  const submitIssue = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      await custodyApi.custodies.create({
        employee: Number(employee),
        amount,
        purpose,
        treasury_account: Number(treasuryAccount),
        issue_date: issueDate,
        ledger_account: ledgerAccount ? Number(ledgerAccount) : null,
      });
      setSuccess("تم صرف العهدة (مدين حساب العهدة / دائن الخزينة).");
      setEmployee("");
      setAmount("");
      setPurpose("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/custody");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر صرف العهدة");
    } finally {
      setSaving(false);
    }
  };

  const submitSettle = async (e: FormEvent) => {
    e.preventDefault();
    if (settleId === null) return;
    const target = custodies.data?.find((c) => c.id === settleId);
    if (!target) return;
    setFormError(null);
    setSuccess(null);
    setSettling(true);
    try {
      const data = await custodyApi.custodies.settle(settleId, {
        lines: settleLines.map((l) => ({
          expense_account: Number(l.expense_account),
          amount: l.amount,
          receipt_ref: l.receipt_ref,
          cost_center: l.cost_center ? Number(l.cost_center) : null,
        })),
        returned_amount: returnedAmount,
        shortage_amount: shortageAmount,
        shortage_reason: shortageReason,
        // المرتجع يعود لحساب الخزينة الذي صُرفت منه العهدة أصلًا
        // (أو الحساب المختار في نموذج الصرف إن غيّره المستخدم).
        treasury_account: Number(treasuryAccount || target.treasury_account),
        settlement_date: settlementDate,
      });
      setSuccess(
        `تمت التسوية — المغطى ${fmtMoney(Number(data.covered_expense))}` +
          (Number(data.payable_amount) > 0
            ? `، والمستحق للموظف ${fmtMoney(Number(data.payable_amount))} (دائن 2200).`
            : "،") +
          (Number(data.shortage_amount) > 0
            ? ` والعجز المحمّل على الموظف ${fmtMoney(Number(data.shortage_amount))} (مدين 1150).`
            : ""),
      );
      setSettleId(null);
      setSettleLines([{ expense_account: "", amount: "", receipt_ref: "", cost_center: "" }]);
      setReturnedAmount("0");
      setShortageAmount("0");
      setShortageReason("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذرت التسوية");
    } finally {
      setSettling(false);
    }
  };

  const reverseIssue = async (id: number) => {
    if (!window.confirm("عكس صرف العهدة؟ سيُعاد المبلغ للخزينة بقيد عكسي.")) return;
    setFormError(null);
    try {
      await custodyApi.custodies.reverseIssue(id);
      setSuccess("تم عكس صرف العهدة.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر عكس الصرف");
    }
  };

  const reverseSettlement = async (id: number) => {
    if (!window.confirm("عكس هذه التسوية؟ ستُعاد العهدة كما كانت.")) return;
    setFormError(null);
    try {
      await custodyApi.settlements.reverse(id);
      setSuccess("تم عكس التسوية.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر عكس التسوية");
    }
  };

  // سداد مستحق الموظف من زيادة مصروفات العهدة (M-041): الـendpoint موجود في
  // الخادم من زمان (`custody/views.py:228`) والرصيد 2200 كان يفضل مفتوحًا
  // لأن الشاشة ما كانش فيها زرار له. المبلغ الافتراضي هو المستحق كاملًا،
  // والحساب هو حساب الخزينة المختار في نموذج الصرف (أو حساب العهدة نفسه).
  const payPayable = async (s: CustodySettlement, fallbackAccount?: number | null) => {
    const account = treasuryAccount || String(fallbackAccount ?? "");
    if (!account) {
      setFormError("اختر حساب الخزينة الذي سيُسدَّد منه المستحق.");
      return;
    }
    const amount = Number(s.payable_amount);
    if (!Number.isFinite(amount) || amount <= 0) {
      setFormError("لا مستحق للموظف على هذه التسوية.");
      return;
    }
    if (
      !window.confirm(
        `سداد ${fmtMoney(amount)} للموظف ${s.employee_name ?? ""} من حساب الخزينة؟ سيُرحَّل قيد يقفل مستحق 2200.`,
      )
    )
      return;
    setFormError(null);
    try {
      await custodyApi.settlements.payPayable(s.id, {
        treasury_account: Number(account),
        amount,
      });
      setSuccess(`تم سداد ${fmtMoney(amount)} للموظف — أُقفل مستحق 2200.`);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر سداد المستحق");
    }
  };

  const settleTarget = custodies.data?.find((c) => c.id === settleId);

  if (custodies.loading || employees.loading) return <Loading />;
  // «لا توجد عهد بعد» كانت تظهر أيضًا عند فشل التحميل — سبب مضلّل.
  if (custodies.error)
    return <LoadError error={custodies.error} onRetry={custodies.retry} />;
  return (
    <div>
      <PageHeader
        title={isNew ? "صرف عهدة جديدة" : "العهد"}
        subtitle={
          isNew
            ? "صرف عهدة لموظف — التسوية بإيصالات المصروفات بعد ذلك"
            : "صرف عهدة لموظف (1160) وتسويتها بإيصالات مصروفات — والزائد عن العهدة مستحق للموظف (2200)"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/custody">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={formError} />
      {success && <div className="alert-success">{success}</div>}

      {isNew && canCreate && (
        <Card title="بيانات العهدة">
          <form onSubmit={submitIssue} className="form-grid">
            <label>
              الموظف
              <select value={employee} onChange={(e) => setEmployee(e.target.value)} required>
                <option value="">اختر موظفًا…</option>
                {(employees.data ?? []).map((emp) => (
                  <option key={emp.id} value={emp.id}>
                    {emp.full_name_ar} ({emp.code})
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
              الغرض
              <input type="text" value={purpose}
                onChange={(e) => setPurpose(e.target.value)} required />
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
              label="حساب الدليل (العهدة)"
              value={ledgerAccount}
              onChange={setLedgerAccount}
              accounts={ledgerTree.data ?? []}
              hint="الحساب اللي العهدة هتترحّل عليه — فارغ = الجذر 1160."
            />
            <label>
              تاريخ الصرف
              <DateInput value={issueDate} onChange={setIssueDate} required />
            </label>
            <div className="form-actions">
              <Button type="submit" disabled={saving}>
                {saving ? "جارٍ الصرف…" : "صرف العهدة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/custody">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="العهد">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/custody/new">+ صرف عهدة</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم الموظف أو الغرض…"
          statusOptions={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))}
          status={filterStatus}
          hideReversed={hideReversed}
          onHideReversedChange={setHideReversed}
          onStatusChange={setFilterStatus}
          showDates
          dateFrom={dateFrom}
          dateTo={dateTo}
          onDateFromChange={setDateFrom}
          onDateToChange={setDateTo}
          count={(custodies.data ?? []).length}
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
          usedIds={(custodies.data ?? []).map((c) => c.ledger_account)}
        />
        {(custodies.data ?? []).length === 0 ? (
          !custodies.error && <EmptyState title="لا توجد عهد بعد." description="اضغط «+ صرف عهدة» لتسجيل أول عهدة لموظف." />
        ) : (
        <div className="table-wrap">
        <table className="table sticky-actions">
          <thead>
            <tr>
              <th>الموظف</th>
              <th>الغرض</th>
              <th>حساب الدليل</th>
              <th className="num">المبلغ</th>
              <th className="num">المتبقي</th>
              <th className="num">المستحق للموظف</th>
              <th>الحالة</th>
              <th>التاريخ</th>
              <th>إجراءات</th>
            </tr>
          </thead>
          <tbody>
            {(custodies.data ?? [])
              .filter((c) => !(hideReversed && isReversedRow(c.status)))
              .map((c) => {
              // الإجراء الأساسي ظاهر والباقي في «…»: العمود المثبّت ١٠rem،
              // وزرّان جنبًا إلى جنب كانا يلتفّان ويطوّلان الصف.
              const canSettle =
                canPost && (c.status === "OPEN" || c.status === "PARTIALLY_SETTLED");
              const canReverseIssue =
                canReverse && c.status === "OPEN" && c.settlements.length === 0;
              const settleAction = canSettle ? (
                <Button variant="outline-secondary" size="sm" type="button" onClick={() => setSettleId(c.id)}>
                  تسوية
                </Button>
              ) : null;
              const reverseAction = canReverseIssue ? (
                <Button variant="outline-danger" size="sm" type="button" onClick={() => reverseIssue(c.id)}>
                  عكس الصرف
                </Button>
              ) : null;
              return (
              <tr key={c.id} className={c.status === "REVERSED" ? "muted" : undefined}>
                <td>{c.employee_name}</td>
                <td>{c.purpose}</td>
                <LedgerAccountCell code={c.ledger_account_code} name={c.ledger_account_name} />
                <td className="num">{fmtMoney(c.amount)}</td>
                <td className="num">{fmtMoney(c.remaining_balance)}</td>
                <td className="num">{fmtMoney(c.payable_to_employee)}</td>
                <td>
                  {c.status === "REVERSED" ? (
                    <span className="badge badge-danger">{STATUS_LABELS[c.status]}</span>
                  ) : (
                    (STATUS_LABELS[c.status] ?? c.status)
                  )}
                  {c.expense_journal ? (
                    <div>
                      <JournalInlineLink onClick={() => setJournalFor(c.expense_journal ?? null)} />
                    </div>
                  ) : null}
                </td>
                <td className="nowrap">{fmtDateDMY(c.issue_date)}</td>
                <td className="row-actions">
                  <RowActions primary={settleAction ?? reverseAction}>
                    {settleAction && reverseAction ? reverseAction : null}
                  </RowActions>
                </td>
              </tr>
              );
            })}
          </tbody>
        </table>
        </div>
        )}
      </Card>

      {settleTarget && (
        <Card title={`تسوية عهدة ${settleTarget.employee_name} — المتبقي ${fmtMoney(settleTarget.remaining_balance)}`}>
          <form onSubmit={submitSettle}>
            {settleLines.map((line, i) => (
              <div key={i} className="form-grid">
                <label>
                  حساب المصروف
                  <select
                    value={line.expense_account}
                    onChange={(e) => {
                      const next = [...settleLines];
                      next[i].expense_account = e.target.value;
                      setSettleLines(next);
                    }}
                    required
                  >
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
                  <input type="number" min="0" step="0.01" value={line.amount}
                    onChange={(e) => {
                      const next = [...settleLines];
                      next[i].amount = e.target.value;
                      setSettleLines(next);
                    }}
                    required />
                </label>
                <label>
                  مركز التكلفة
                  <select
                    value={line.cost_center}
                    onChange={(e) => {
                      const next = [...settleLines];
                      next[i].cost_center = e.target.value;
                      setSettleLines(next);
                    }}
                  >
                    <option value="">بدون</option>
                    {(costCenters.data ?? [])
                      .filter((c) => c.is_active)
                      .map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.code} — {c.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  مرجع الإيصال
                  <input type="text" value={line.receipt_ref}
                    onChange={(e) => {
                      const next = [...settleLines];
                      next[i].receipt_ref = e.target.value;
                      setSettleLines(next);
                    }}
                    required />
                </label>
              </div>
            ))}
            <Button size="sm" variant="secondary" type="button" onClick={() =>
                setSettleLines([
                  ...settleLines,
                  { expense_account: "", amount: "", receipt_ref: "", cost_center: "" },
                ])
              }
            >
              + سطر مصروف
            </Button>
            <div className="form-grid">
              <label>
                المرتجع نقدًا (إلى الخزينة)
                <input type="number" min="0" step="0.01" value={returnedAmount}
                  onChange={(e) => setReturnedAmount(e.target.value)} />
              </label>
              <label>
                عجز محمّل على الموظف (1150)
                <input type="number" min="0" step="0.01" value={shortageAmount}
                  onChange={(e) => setShortageAmount(e.target.value)} />
              </label>
              <label>
                سبب العجز
                <input type="text" value={shortageReason}
                  onChange={(e) => setShortageReason(e.target.value)}
                  placeholder="مطلوب إذا وُجد عجز" />
              </label>
              <label>
                تاريخ التسوية
                <DateInput value={settlementDate} onChange={setSettlementDate} required />
              </label>
            </div>
            <div className="form-actions">
              <Button type="submit" disabled={settling}>
                {settling ? "جارٍ التسوية…" : "حفظ التسوية"}
              </Button>
              <Button variant="secondary" type="button" onClick={() => setSettleId(null)}>
                إلغاء
              </Button>
            </div>
          </form>
          {settleTarget.settlements.length > 0 && (
            <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>التاريخ</th>
                  <th>المصروف</th>
                  <th>المغطى</th>
                  <th className="num">المستحق</th>
                  <th className="num">المرتجع</th>
                  <th className="num">العجز</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {settleTarget.settlements.map((s) => (
                  <tr key={s.id}>
                    <td className="nowrap">{fmtDateDMY(s.settlement_date)}</td>
                    <td className="num">{fmtMoney(s.total_expenses)}</td>
                    <td className="num">{fmtMoney(s.covered_expense)}</td>
                    <td className="num">{fmtMoney(s.payable_amount)}</td>
                    <td className="num">{fmtMoney(s.returned_amount)}</td>
                    <td className="num">{fmtMoney(s.shortage_amount ?? 0)}</td>
                    <td>{s.status === "REVERSED" ? "معكوسة" : "مرحّلة"}</td>
                    <td>
                      {Number(s.payable_amount) > 0 && s.status !== "REVERSED" && canPost && (
                        <Button
                          size="sm"
                          variant="outline-secondary"
                          type="button"
                          onClick={() => void payPayable(s, settleTarget?.treasury_account)}
                          title="سداد مستحق الموظف من زيادة مصروفات العهدة"
                        >
                          سداد المستحق
                        </Button>
                      )}{" "}
                      {canReverse && s.status !== "REVERSED" && (
                        <Button size="sm" variant="outline-danger" type="button" onClick={() => reverseSettlement(s.id)}>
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
        <JournalEntryCard entryId={journalFor} title="قيد تسوية العهدة" onClose={() => setJournalFor(null)} />
      )}
        </>
      )}
    </div>
  );
}
