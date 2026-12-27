import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  type Account,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import {
  cashCommitmentsApi,
  type CashCommitment,
  type MonthlyPlanning,
} from "./api";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

const TYPE_LABELS: Record<string, string> = {
  TAX: "ضرائب",
  RENT: "إيجار",
  PAYROLL: "مرتبات",
  OTHER: "أخرى",
};

const STATUS_LABELS: Record<string, string> = {
  OPEN: "مفتوح",
  PARTIALLY_PAID: "مسدد جزئيًا",
  PAID: "مسدد",
};

const MONTH_NAMES = [
  "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
  "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
];

function today(): string {
  return todayISO();
}

export default function CashCommitmentsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("cash_commitments:create") && hasPerm("core:branch_all");
  const canPost = hasPerm("cash_commitments:post");
  const canReverse = hasPerm("cash_commitments:reverse");
  const companyId = companyIdOf(user);

  const [filterType, setFilterType] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [formError, setFormError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/cash_commitments/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);

  const [type, setType] = useState("OTHER");
  const [title, setTitle] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("");
  const [exchangeRate, setExchangeRate] = useState("");
  const [dueDate, setDueDate] = useState(today());
  const [payableAccount, setPayableAccount] = useState("");

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [payAmount, setPayAmount] = useState("");
  const [payTreasury, setPayTreasury] = useState("");
  const [payRate, setPayRate] = useState("");
  const [payDate, setPayDate] = useState(today());

  const [planYear, setPlanYear] = useState(
    String(new Date().getFullYear()),
  );

  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );
  const currencies = useLoad<{
    base_currency: { id: number; code: string; name_ar: string };
    currencies: { id: number; code: string; name_ar: string }[];
  }>(
    () =>
      apiGet<{
        base_currency: { id: number; code: string; name_ar: string };
        currencies: { id: number; code: string; name_ar: string }[];
      }>(`/currency/list/?company=${companyId}`),
    [companyId],
  );
  const commitmentsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (filterType) q.set("type", filterType);
    if (filterStatus) q.set("status", filterStatus);
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/cash_commitments/commitments/?${q.toString()}`;
  };
  const commitments = useLoad<CashCommitment[]>(
    () => apiGet<CashCommitment[]>(commitmentsQuery()),
    [companyId, filterType, filterStatus, debouncedSearch],
  );
  const planning = useLoad<MonthlyPlanning>(
    () =>
      cashCommitmentsApi.commitments.planning(
        companyId ?? 0,
        Number(planYear) || new Date().getFullYear(),
      ),
    [companyId, planYear],
  );

  const payableAccounts = (glAccounts.data ?? []).filter(
    (a) => a.kind === "liability" || a.kind === "expense",
  );
  const selected =
    (commitments.data ?? []).find((c) => c.id === selectedId) ?? null;
  const plan = planning.data;
  const baseCurrencyId = currencies.data?.base_currency.id;
  const isForeign =
    currency !== "" && baseCurrencyId !== undefined &&
    Number(currency) !== baseCurrencyId;

  const refresh = async () => {
    commitments.setData(await apiGet<CashCommitment[]>(commitmentsQuery()));
    planning.setData(
      await cashCommitmentsApi.commitments.planning(
        companyId ?? 0,
        Number(planYear) || new Date().getFullYear(),
      ),
    );
  };

  const submitCreate = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      await cashCommitmentsApi.commitments.create({
        type,
        title,
        amount,
        currency: Number(currency),
        exchange_rate: exchangeRate || undefined,
        due_date: dueDate,
        payable_account: Number(payableAccount),
      });
      setSuccess("تم تسجيل الالتزام النقدي — بلا قيد (جدول تخطيط على حساب مستحق قائم).");
      setTitle("");
      setAmount("");
      setExchangeRate("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/cash_commitments");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر تسجيل الالتزام");
    } finally {
      setSaving(false);
    }
  };

  const submitPay = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedId === null) return;
    const account = (treasuryAccounts.data ?? []).find((t) => String(t.id) === payTreasury);
    if (
      !window.confirm(
        `ترحيل دفعة ${fmtMoney(Number(payAmount) || 0)}` +
          (selected ? ` ${selected.currency_code} على التزام «${selected.title}»` : "") +
          ` من ${account?.name ?? "الخزينة"}؟ ستُرحّل حركة خزينة وقيد مدين الحساب المستحق.`,
      )
    )
      return;
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      const data = await cashCommitmentsApi.commitments.pay(selectedId, {
        amount: payAmount,
        treasury_account: Number(payTreasury),
        payment_date: payDate,
        exchange_rate: payRate || undefined,
      });
      setSuccess(
        `تم ترحيل الدفعة ${fmtMoney(data.amount_base)} (مدين الحساب المستحق / دائن الخزينة).`,
      );
      setPayAmount("");
      setPayRate("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذرت الدفعة");
    } finally {
      setSaving(false);
    }
  };

  const reversePayment = async (id: number) => {
    if (!window.confirm("عكس هذه الدفعة؟ سيعود المبلغ للخزينة.")) return;
    setFormError(null);
    try {
      await cashCommitmentsApi.payments.reverse(id);
      setSuccess("تم عكس الدفعة.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر عكس الدفعة");
    }
  };

  if (commitments.loading) return <Loading />;
  return (
    <div>
      <PageHeader
        title={isNew ? "التزام نقدي جديد" : "الالتزامات النقدية المجدولة"}
        subtitle={isNew ? "التزام بتاريخ استحقاق — الدفعات من الخزينة بعد ذلك" : "ضرائب وإيجارات ومرتبات مستحقة بتواريخ — دفعات جزئية من الخزينة، مع تقرير تخطيط نقدي شهري"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/cash_commitments">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={formError} />
      {success && <div className="alert-success">{success}</div>}

      {isNew && canCreate && (
        <Card title="بيانات الالتزام">
          <form onSubmit={submitCreate} className="form-grid">
            <label>
              النوع
              <select value={type} onChange={(e) => setType(e.target.value)} required>
                {Object.entries(TYPE_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </label>
            <label>
              البيان
              <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} required />
            </label>
            <label>
              المبلغ
              <input type="number" min="0" step="0.01" value={amount}
                onChange={(e) => setAmount(e.target.value)} required />
            </label>
            <label>
              العملة
              <select value={currency} onChange={(e) => setCurrency(e.target.value)} required>
                <option value="">اختر…</option>
                {(currencies.data?.currencies ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.name_ar}
                  </option>
                ))}
              </select>
            </label>
            {isForeign && (
              <label>
                سعر الصرف (أساسي لكل وحدة)
                <input type="number" min="0" step="0.000001" value={exchangeRate}
                  onChange={(e) => setExchangeRate(e.target.value)} required />
              </label>
            )}
            <label>
              تاريخ الاستحقاق
              <DateInput value={dueDate} onChange={setDueDate} required />
            </label>
            <label>
              الحساب المستحق
              <select value={payableAccount} onChange={(e) => setPayableAccount(e.target.value)} required>
                <option value="">اختر…</option>
                {payableAccounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} — {a.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <Button type="submit" disabled={saving}>
              {saving ? "جارٍ التسجيل…" : "تسجيل الالتزام"}
            </Button>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="الالتزامات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/cash_commitments/new">+ التزام نقدي</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالبيان أو الحساب المستحق…"
          statusOptions={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))}
          status={filterStatus}
          onStatusChange={setFilterStatus}
          count={(commitments.data ?? []).length}
          onClear={() => {
            setSearch("");
            setFilterStatus("");
            setFilterType("");
          }}
        />
        <div style={{ display: "flex", gap: "0.5rem", marginBottom: "0.75rem", flexWrap: "wrap" }}>
          {(["", ...Object.keys(TYPE_LABELS)] as string[]).map((t) => (
            <Button type="button"
              size="sm"
              variant={filterType === t ? "primary" : "secondary"}
              key={t || "all"}
              onClick={() => setFilterType(t)}
            >
              {t === "" ? "الكل" : TYPE_LABELS[t]}
            </Button>
          ))}
        </div>
          <DataTable
            tableClassName="table--mobile-cards"
            rows={commitments.data ?? []}
            rowKey={(c) => c.id}
            columns={[
              {
                key: "c0",
                header: "البيان",
                render: (c) => c.title,
              },
              {
                key: "c1",
                header: "النوع",
                render: (c) => TYPE_LABELS[c.type] ?? c.type,
              },
              {
                key: "c2",
                header: "المبلغ",
                numeric: true,
                render: (c) => `${fmtMoney(c.amount)} ${c.currency_code}`,
              },
              {
                key: "c3",
                header: "بالأساسي",
                numeric: true,
                render: (c) => fmtMoney(c.amount_base),
              },
              {
                key: "c4",
                header: "المتبقي",
                numeric: true,
                render: (c) => `${fmtMoney(c.remaining_amount)} ${c.currency_code}`,
              },
              {
                key: "c5",
                header: "الاستحقاق",
                render: (c) => fmtDateDMY(c.due_date),
              },
              {
                key: "c6",
                header: "الحالة",
                render: (c) => STATUS_LABELS[c.status] ?? c.status,
              },
              {
                key: "c7",
                header: "",
                render: (c) => (
                  <>
  {canPost && c.status !== "PAID" && (
    <Button type="button" size="sm" variant="secondary" onClick={() => setSelectedId(c.id)}>
      دفع
    </Button>
  )}
                  </>
                ),
              },
            ]}
          />
        {(commitments.data ?? []).length === 0 && <EmptyState title="لا توجد التزامات نقدية بعد." />}
      </Card>

      {selected && canPost && (
        <Card title={`دفعة من التزام: ${selected.title} — المتبقي ${fmtMoney(selected.remaining_amount)} ${selected.currency_code}`}>
          <form onSubmit={submitPay} className="form-grid">
            <label>
              مبلغ الدفعة (بعملة الالتزام: {selected.currency_code})
              <input type="number" min="0" step="0.01" value={payAmount}
                onChange={(e) => setPayAmount(e.target.value)} required />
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
            {selected.currency_code !== plan?.currency && (
              <label>
                سعر الصرف لحظة الدفع
                <input type="number" min="0" step="0.000001" value={payRate}
                  onChange={(e) => setPayRate(e.target.value)} required />
              </label>
            )}
            <label>
              تاريخ الدفع
              <DateInput value={payDate} onChange={setPayDate} required />
            </label>
            <Button type="submit" disabled={saving}>
              ترحيل الدفعة
            </Button>
          </form>

          <h4 style={{ marginTop: "1rem" }}>الدفعات</h4>
          <DataTable
            tableClassName="table--mobile-cards"
            rows={selected.payments}
            rowKey={(p) => p.id}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (p) => fmtDateDMY(p.payment_date),
              },
              {
                key: "c1",
                header: "المبلغ",
                numeric: true,
                render: (p) => fmtMoney(p.amount),
              },
              {
                key: "c2",
                header: "بالأساسي",
                numeric: true,
                render: (p) => fmtMoney(p.amount_base),
              },
              {
                key: "c3",
                header: "الحالة",
                render: (p) => p.status === "POSTED" ? "مرحّلة" : "معكوسة",
              },
              {
                key: "c4",
                header: "",
                render: (p) => (
                  <>
  {canReverse && p.status === "POSTED" && (
    <Button type="button" size="sm" variant="outline-danger" onClick={() => reversePayment(p.id)}>
      عكس
    </Button>
  )}
                  </>
                ),
              },
            ]}
          />
          {selected.payments.length === 0 && <p className="muted">لا دفعات بعد.</p>}
        </Card>
      )}

      <Card title="التخطيط النقدي الشهري">
        <label style={{ display: "block", marginBottom: "0.75rem" }}>
          السنة
          <input
            type="number"
            value={planYear}
            onChange={(e) => setPlanYear(e.target.value)}
            style={{ marginInlineStart: "0.5rem", width: "120px" }}
          />
        </label>
        {planning.loading ? (
          <Loading />
        ) : plan ? (
          <>
            <p className="muted">
              النقدية المتاحة في الخزائن: {fmtMoney(plan.cash_available)}{" "}
              {plan.currency} — متأخر قبل السنة:{" "}
              {fmtMoney(plan.overdue_before_year_base)}{" "}
              ({plan.overdue_count} التزام)
            </p>
            <DataTable
              tableClassName="table--mobile-cards"
              rowKey={(m) => m.month}
              emptyMessage="لا التزامات في هذه السنة."
              columns={[
                {
                  key: "month",
                  header: "الشهر",
                  text: true,
                  render: (m) => `${MONTH_NAMES[m.month - 1]} ${plan.year}`,
                },
                {
                  key: "due",
                  header: "المستحق (بالأساسي)",
                  align: "end",
                  width: "9.5rem",
                  render: (m) => fmtMoney(m.due_base),
                },
                {
                  key: "paid",
                  header: "المدفوع",
                  align: "end",
                  width: "8rem",
                  render: (m) => fmtMoney(m.paid_base),
                },
                {
                  key: "remaining",
                  header: "المتبقي",
                  align: "end",
                  width: "8rem",
                  emphasis: "total",
                  render: (m) => fmtMoney(m.remaining_base),
                },
                {
                  key: "count",
                  header: "عدد الالتزامات",
                  align: "end",
                  width: "7.5rem",
                  render: (m) => m.commitments_count,
                },
              ]}
              rows={plan.months}
              footer={[
                <strong key="label">الإجمالي</strong>,
                fmtMoney(plan.totals.due_base),
                fmtMoney(plan.totals.paid_base),
                fmtMoney(plan.totals.remaining_base),
                null,
              ]}
            />
          </>
        ) : (
          <p className="muted">تعذر تحميل التخطيط.</p>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
