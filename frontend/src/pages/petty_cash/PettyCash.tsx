import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  costCentersApi,
  fmtMoney,
  hrApi,
  type Account,
  type CostCenter,
  type Employee,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { DataTable, Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { ListFilters, useDebouncedValue } from "../../components/ListFilters";
import { pettyCashApi, type PettyCashFund } from "./api";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { EmptyState } from "../../components/EmptyState";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";

const STATUS_LABELS: Record<string, string> = {
  ACTIVE: "نشط",
  CLOSED: "مغلق",
};

function today(): string {
  return todayISO();
}

export default function PettyCashPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("petty_cash:create");
  const canPost = hasPerm("petty_cash:post");
  const canReverse = hasPerm("petty_cash:reverse");
  const companyId = companyIdOf(user);

  const [filterStatus, setFilterStatus] = useState("");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [formError, setFormError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/petty_cash/new"));
  const navigate = useNavigate();
  const [saving, setSaving] = useState(false);

  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [custodian, setCustodian] = useState("");
  const [approvedAmount, setApprovedAmount] = useState("");
  const [fundingAmount, setFundingAmount] = useState("");
  const [fundingTreasury, setFundingTreasury] = useState("");

  const [selectedId, setSelectedId] = useState<number | null>(null);
  // قيد العملية المفتوح: القيد يبان من الشاشة بسطوره (قاعدة ٢٧ ديسمبر).
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [expenseAccount, setExpenseAccount] = useState("");
  // مركز التكلفة (بند ٨٧): اختياري في الشاشة، والخادم يفرضه إذا كانت
  // الشركة تعمل بمراكز نشطة والحساب تحليلي.
  const [costCenter, setCostCenter] = useState("");
  const [expenseAmount, setExpenseAmount] = useState("");
  const [expenseDescription, setExpenseDescription] = useState("");
  const [receiptRef, setReceiptRef] = useState("");
  const [expenseDate, setExpenseDate] = useState(today());
  const [settleAmount, setSettleAmount] = useState("");
  const [settleTreasury, setSettleTreasury] = useState("");
  const [countedAmount, setCountedAmount] = useState("");
  const [toEmployee, setToEmployee] = useState("");
  const [handoverCounted, setHandoverCounted] = useState("");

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
  const fundsQuery = () => {
    const q = new URLSearchParams();
    q.set("company", String(companyId ?? 0));
    if (filterStatus) q.set("status", filterStatus);
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `/petty_cash/funds/?${q.toString()}`;
  };
  const funds = useLoad<PettyCashFund[]>(
    () => apiGet<PettyCashFund[]>(fundsQuery()),
    [companyId, filterStatus, debouncedSearch],
  );

  const expenseAccounts = (glAccounts.data ?? []).filter(
    (a) => a.kind === "expense",
  );
  const costCenters = useLoad<CostCenter[]>(
    () => costCentersApi.list(companyId ?? 0),
    [companyId],
  );
  const selected = (funds.data ?? []).find((f) => f.id === selectedId) ?? null;

  const refresh = async () => {
    funds.setData(await apiGet<PettyCashFund[]>(fundsQuery()));
  };

  // مبلغ موجب من حقل نصي: الفراغ أو غير الرقم لا يُرسل ليُرفض برسالة صيغة بعيدة.
  const positive = (label: string, raw: string): string | null => {
    const text = String(raw ?? "").trim();
    const value = text === "" ? NaN : Number(text);
    if (!Number.isFinite(value) || value <= 0) return `${label}: أدخل مبلغًا أكبر من صفر.`;
    return null;
  };
  // المبلغ المجرود/المسلَّم: الصفر صحيح (درج فارغ) لكن الفراغ ليس صفرًا.
  const nonNegative = (label: string, raw: string): string | null => {
    const text = String(raw ?? "").trim();
    if (text === "") return `${label}: أدخل المبلغ المجرود.`;
    const value = Number(text);
    if (!Number.isFinite(value) || value < 0) return `${label}: المبلغ غير صحيح.`;
    return null;
  };
  const submitCreate = async (e: FormEvent) => {
    e.preventDefault();
    const amountError = positive("المبلغ المعتمد", approvedAmount) ?? positive("التمويل الافتتاحي", fundingAmount);
    if (amountError) return setFormError(amountError);
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      await pettyCashApi.funds.create({
        name,
        code,
        custodian: Number(custodian),
        approved_amount: approvedAmount,
        initial_funding_amount: fundingAmount,
        funding_treasury_account: Number(fundingTreasury),
        funding_date: today(),
      });
      setSuccess("تم إنشاء الصندوق وتمويله من الخزينة (مدين 1020 / دائن الخزينة).");
      setName("");
      setCode("");
      setApprovedAmount("");
      setFundingAmount("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/petty_cash");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر إنشاء الصندوق");
    } finally {
      setSaving(false);
    }
  };

  const submitExpense = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedId === null) return;
    const amountError = positive("مبلغ المصروف", expenseAmount);
    if (amountError) return setFormError(amountError);
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      await pettyCashApi.funds.expense(selectedId, {
        expense_account: Number(expenseAccount),
        amount: expenseAmount,
        description: expenseDescription,
        receipt_ref: receiptRef,
        expense_date: expenseDate,
        cost_center: costCenter ? Number(costCenter) : null,
      });
      setSuccess("تم ترحيل المصروف (مدين حساب المصروف / دائن 1020).");
      setExpenseAmount("");
      setExpenseDescription("");
      setReceiptRef("");
      setCostCenter("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر ترحيل المصروف");
    } finally {
      setSaving(false);
    }
  };

  const submitSettle = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedId === null) return;
    if (String(settleAmount ?? "").trim() !== "" && Number(settleAmount) <= 0) {
      return setFormError("مبلغ إعادة التعبئة يجب أن يكون أكبر من صفر، أو اتركه فارغًا.");
    }
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      const data = await pettyCashApi.funds.settle(selectedId, {
        replenishment_amount: settleAmount || undefined,
        treasury_account: Number(settleTreasury),
        settlement_date: today(),
      });
      setSuccess(
        `تمت إعادة التعبئة بمبلغ ${fmtMoney(data.replenishment_amount)} (مدين 1020 / دائن الخزينة).`,
      );
      setSettleAmount("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذرت التسوية");
    } finally {
      setSaving(false);
    }
  };

  const submitCount = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedId === null) return;
    const countError = nonNegative("الجرد", countedAmount);
    if (countError) return setFormError(countError);
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      const data = await pettyCashApi.funds.count(selectedId, {
        counted_amount: countedAmount,
        count_date: today(),
      });
      setSuccess(
        Number(data.difference) === 0
          ? "الجرد مطابق — لا فرق."
          : `فرق الجرد ${fmtMoney(data.difference)} وقد رُحّل قيد تسويته.`,
      );
      setCountedAmount("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر الجرد");
    } finally {
      setSaving(false);
    }
  };

  const submitHandover = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedId === null) return;
    const handoverError = nonNegative("التسليم", handoverCounted);
    if (handoverError) return setFormError(handoverError);
    setFormError(null);
    setSuccess(null);
    setSaving(true);
    try {
      await pettyCashApi.funds.handover(selectedId, {
        to_employee: Number(toEmployee),
        counted_amount: handoverCounted,
        handover_date: today(),
      });
      setSuccess("تم تسليم الصندوق للأمين الجديد.");
      setToEmployee("");
      setHandoverCounted("");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر التسليم");
    } finally {
      setSaving(false);
    }
  };

  const closeFund = async (fund: PettyCashFund) => {
    if (!window.confirm(`إغلاق صندوق ${fund.name}؟ سيُردّ المتبقي للخزينة أولًا.`)) return;
    setFormError(null);
    try {
      await pettyCashApi.funds.close(fund.id, {
        treasury_account: Number(fund.funding_treasury_account),
      });
      setSuccess("تم إغلاق الصندوق وردّ المتبقي للخزينة.");
      setSelectedId(null);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر الإغلاق");
    }
  };

  // إلغاء تمويل صندوق أُنشئ بالخطأ: عكس حركة التمويل وقيدها ووسم الصندوق ملغى.
  const cancelFunding = async (fund: PettyCashFund) => {
    if (
      !window.confirm(
        `إلغاء تمويل صندوق ${fund.name}؟ سيُعكس قيد التمويل وحركة الخزينة ويُوسم الصندوق ملغى.`,
      )
    )
      return;
    setFormError(null);
    try {
      await pettyCashApi.funds.cancelFunding(fund.id);
      setSuccess("أُلغي تمويل الصندوق — عُكس القيد ورُدّ المبلغ للخزينة.");
      setSelectedId(null);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر إلغاء التمويل");
    }
  };

  const reverseExpense = async (id: number) => {
    if (!window.confirm("عكس هذا المصروف؟ سيُستعاد رصيد الصندوق بقيد عكسي.")) return;
    setFormError(null);
    try {
      await pettyCashApi.expenses.reverse(id);
      setSuccess("تم عكس المصروف.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر عكس المصروف");
    }
  };

  const reverseSettlement = async (id: number) => {
    if (!window.confirm("عكس هذه التسوية؟ سيعود مبلغ إعادة التعبئة للخزينة.")) return;
    setFormError(null);
    try {
      await pettyCashApi.settlements.reverse(id);
      setSuccess("تم عكس التسوية.");
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذر عكس التسوية");
    }
  };

  if (funds.loading || employees.loading) return <Loading />;
  return (
    <div>
      <PageHeader
        title={isNew ? "صندوق نثريات جديد" : "صندوق النثريات"}
        subtitle={isNew ? "صندوق نقدي صغير — التمويل من الخزينة عند الإنشاء" : "صندوق نقدي صغير مستقل (حساب 1020) — غير الخزينة العامة (1000) وغير عهد الموظفين (1160)"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/petty_cash">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={formError} />
      {success && <div className="alert-success">{success}</div>}

      {isNew && canCreate && (
        <Card title="بيانات الصندوق">
          <form onSubmit={submitCreate} className="form-grid">
            <label>
              اسم الصندوق
              <input type="text" value={name} onChange={(e) => setName(e.target.value)} required />
            </label>
            <label>
              الكود
              <input type="text" value={code} onChange={(e) => setCode(e.target.value)} required />
            </label>
            <label>
              أمين الصندوق
              <select value={custodian} onChange={(e) => setCustodian(e.target.value)} required>
                <option value="">اختر موظفًا…</option>
                {(employees.data ?? []).map((emp) => (
                  <option key={emp.id} value={emp.id}>
                    {emp.full_name_ar} ({emp.code})
                  </option>
                ))}
              </select>
            </label>
            <label>
              المبلغ المعتمد
              <input type="number" min="0" step="0.01" value={approvedAmount}
                onChange={(e) => setApprovedAmount(e.target.value)} required />
            </label>
            <label>
              التمويل الأولي
              <input type="number" min="0" step="0.01" value={fundingAmount}
                onChange={(e) => setFundingAmount(e.target.value)} required />
            </label>
            <label>
              من حساب الخزينة
              <select value={fundingTreasury} onChange={(e) => setFundingTreasury(e.target.value)} required>
                <option value="">اختر…</option>
                {(treasuryAccounts.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} — {fmtMoney(t.current_balance)}
                  </option>
                ))}
              </select>
            </label>
            <Button type="submit" disabled={saving}>
              {saving ? "جارٍ الإنشاء…" : "إنشاء الصندوق وتمويله"}
            </Button>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="الصناديق">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/petty_cash/new">+ صندوق نثريات</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث باسم الصندوق أو الكود أو الأمين…"
          statusOptions={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))}
          status={filterStatus}
          onStatusChange={setFilterStatus}
          count={(funds.data ?? []).length}
          onClear={() => {
            setSearch("");
            setFilterStatus("");
          }}
        />
        {(funds.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد صناديق نثريات بعد." description="اضغط «+ صندوق نثريات» لإنشاء أول صندوق." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rows={funds.data ?? []}
            rowKey={(f) => f.id}
            columns={[
              {
                key: "c0",
                header: "الصندوق",
                emphasis: "name",
                render: (f) => f.name,
                secondary: (f) => f.code,
              },
              {
                key: "c1",
                header: "الأمين",
                render: (f) => f.custodian_name,
              },
              {
                key: "c2",
                header: "المعتمد",
                numeric: true,
                render: (f) => fmtMoney(f.approved_amount),
              },
              {
                key: "c3",
                header: "الرصيد الحالي",
                numeric: true,
                render: (f) => fmtMoney(f.current_balance),
              },
              {
                key: "c4",
                header: "المصروف",
                numeric: true,
                render: (f) => fmtMoney(f.spent_total),
              },
              {
                key: "c5",
                header: "يلزم تعبئته",
                numeric: true,
                render: (f) => fmtMoney(f.replenishment_needed),
              },
              {
                key: "c6",
                header: "الحالة",
                render: (f) => STATUS_LABELS[f.status] ?? f.status,
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (f) => (
                  <>
  {/* «مفيش زحمة»: التفاصيل والإغلاق ظاهران، وإلغاء التمويل (الأقل استخدامًا)
      داخل «…». */}
  <RowActions
    compact
    primary={
      <>
        <Button size="sm" variant="secondary" type="button" onClick={() => setSelectedId(f.id)}>
          التفاصيل
        </Button>
        {canPost && f.status === "ACTIVE" && (
          <Button size="sm" variant="outline-danger" type="button" onClick={() => closeFund(f)}>
            إغلاق
          </Button>
        )}
      </>
    }
  >
    {canPost && f.status === "ACTIVE" && Boolean(f.funding_transaction) && (
      <Button size="sm" variant="secondary" type="button" onClick={() => void cancelFunding(f)}>
        إلغاء التمويل
      </Button>
    )}
  </RowActions>
                  </>
                ),
              },
            ]}
          />
        )}
      </Card>

      {selected && (
        <Card title={`صندوق ${selected.name} — الرصيد ${fmtMoney(selected.current_balance)}`}>
          {canPost && selected.status === "ACTIVE" && (
            <>
              <form onSubmit={submitExpense} className="form-grid">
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
                  <input type="number" min="0" step="0.01" value={expenseAmount}
                    onChange={(e) => setExpenseAmount(e.target.value)} required />
                </label>
                <label>
                  البيان
                  <input type="text" value={expenseDescription}
                    onChange={(e) => setExpenseDescription(e.target.value)} required />
                </label>
                <label>
                  مرجع الإيصال
                  <input type="text" value={receiptRef}
                    onChange={(e) => setReceiptRef(e.target.value)} required />
                </label>
                <label>
                  مركز التكلفة
                  <select value={costCenter} onChange={(e) => setCostCenter(e.target.value)}>
                    <option value="">بدون مركز</option>
                    {(costCenters.data ?? []).filter((c) => c.is_active).map((c) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.code} — {c.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  التاريخ
                  <DateInput value={expenseDate} onChange={setExpenseDate} required />
                </label>
                <Button type="submit" disabled={saving}>
                  ترحيل المصروف
                </Button>
              </form>

              <form onSubmit={submitSettle} className="form-grid" style={{ marginTop: "1rem" }}>
                <label>
                  مبلغ إعادة التعبئة (فارغ = ما يلزم للمعتمد: {fmtMoney(selected.replenishment_needed)})
                  <input type="number" min="0" step="0.01" value={settleAmount}
                    onChange={(e) => setSettleAmount(e.target.value)} />
                </label>
                <label>
                  من حساب الخزينة
                  <select value={settleTreasury} onChange={(e) => setSettleTreasury(e.target.value)} required>
                    <option value="">اختر…</option>
                    {(treasuryAccounts.data ?? []).map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} — {fmtMoney(t.current_balance)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button type="submit" disabled={saving}>
                  تسوية (إعادة تعبئة)
                </Button>
              </form>

              <form onSubmit={submitCount} className="form-grid" style={{ marginTop: "1rem" }}>
                <label>
                  جرد الصندوق — المبلغ المعدود
                  <input type="number" min="0" step="0.01" value={countedAmount}
                    onChange={(e) => setCountedAmount(e.target.value)} required />
                </label>
                <Button type="submit" disabled={saving}>
                  جرد
                </Button>
              </form>

              <form onSubmit={submitHandover} className="form-grid" style={{ marginTop: "1rem" }}>
                <label>
                  تسليم لأمين جديد
                  <select value={toEmployee} onChange={(e) => setToEmployee(e.target.value)} required>
                    <option value="">اختر موظفًا…</option>
                    {(employees.data ?? [])
                      .filter((emp) => emp.id !== selected.custodian)
                      .map((emp) => (
                        <option key={emp.id} value={emp.id}>
                          {emp.full_name_ar} ({emp.code})
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  النقد المعدود عند التسليم
                  <input type="number" min="0" step="0.01" value={handoverCounted}
                    onChange={(e) => setHandoverCounted(e.target.value)} required />
                </label>
                <Button type="submit" disabled={saving}>
                  تسليم الصندوق
                </Button>
              </form>
            </>
          )}

          <h4 style={{ marginTop: "1rem" }}>المصروفات</h4>
          <DataTable
            tableClassName="table--mobile-cards"
            rows={selected.expenses}
            rowKey={(ex) => ex.id}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (ex) => fmtDateDMY(ex.expense_date),
              },
              {
                key: "c1",
                header: "البيان",
                render: (ex) => ex.description,
              },
              {
                key: "c2",
                header: "الحساب",
                render: (ex) => `${ex.expense_account_code ?? "—"} — ${ex.expense_account_name ?? ""}`,
              },
              {
                key: "c3",
                header: "المبلغ",
                numeric: true,
                render: (ex) => fmtMoney(ex.amount),
              },
              {
                key: "c4",
                header: "الحالة",
                render: (ex) => (
                  <>
                    {ex.status === "POSTED" ? "مرحّل" : "معكوس"}
                    {ex.journal ? (
                      <div>
                        <JournalInlineLink
                          number={ex.journal_number}
                          onClick={() => setJournalFor(Number(ex.journal))}
                        />
                      </div>
                    ) : null}
                  </>
                ),
              },
              // عمود الإجراءات بيظهر بس لصاحب صلاحية العكس (٢٣/١٢).
              ...(canReverse
                ? [
                    {
                      key: "actions",
                      header: "إجراءات",
                      render: (ex: (typeof selected.expenses)[number]) =>
                        ex.status === "POSTED" ? (
                          <Button
                            size="sm"
                            variant="outline-danger"
                            type="button"
                            onClick={() => reverseExpense(ex.id)}
                          >
                            عكس
                          </Button>
                        ) : (
                          "—"
                        ),
                    },
                  ]
                : []),
            ]}
          />
          {selected.expenses.length === 0 && <EmptyState title="لا مصروفات على هذا الصندوق بعد." />}

          <h4 style={{ marginTop: "1rem" }}>التسويات (إعادة التعبئة)</h4>
          <DataTable
            tableClassName="table--mobile-cards"
            rows={selected.settlements}
            rowKey={(s) => s.id}
            columns={[
              {
                key: "c0",
                header: "التاريخ",
                render: (s) => fmtDateDMY(s.settlement_date),
              },
              {
                key: "c1",
                header: "المبلغ",
                numeric: true,
                render: (s) => fmtMoney(s.replenishment_amount),
              },
              {
                key: "c2",
                header: "الحالة",
                render: (s) => s.status === "POSTED" ? "مرحّلة" : "معكوسة",
              },
              ...(canReverse
                ? [
                    {
                      key: "actions",
                      header: "إجراءات",
                      render: (s: (typeof selected.settlements)[number]) =>
                        s.status === "POSTED" ? (
                          <Button
                            size="sm"
                            variant="outline-danger"
                            type="button"
                            onClick={() => reverseSettlement(s.id)}
                          >
                            عكس
                          </Button>
                        ) : (
                          "—"
                        ),
                    },
                  ]
                : []),
            ]}
          />
          {selected.settlements.length === 0 && <p className="muted">لا تسويات بعد.</p>}

          <h4 style={{ marginTop: "1rem" }}>الجرد والتسليم</h4>
          <DataTable
            tableClassName="table--mobile-cards"
            rowKey={(row) => row.rowKey}
            emptyMessage="لا جرد ولا تسليم بعد."
            columns={[
              { key: "date", header: "التاريخ", width: "6.5rem", render: (row) => fmtDateDMY(row.date) },
              {
                key: "kind",
                header: "النوع",
                text: true,
                render: (row) => (
                  <>
                    {row.kind}
                    {row.journal ? (
                      <div>
                        <JournalInlineLink
                          number={row.journal_number}
                          onClick={() => setJournalFor(Number(row.journal))}
                        />
                      </div>
                    ) : null}
                  </>
                ),
              },
              {
                key: "counted",
                header: "المعدود",
                align: "end",
                width: "8rem",
                render: (row) => fmtMoney(row.counted),
              },
              {
                key: "expected",
                header: "المتوقع",
                align: "end",
                width: "8rem",
                render: (row) => fmtMoney(row.expected),
              },
              {
                key: "difference",
                header: "الفرق",
                align: "end",
                width: "7rem",
                render: (row) => fmtMoney(row.difference),
              },
            ]}
            rows={[
              ...selected.counts.map((c) => ({
                rowKey: `c-${c.id}`,
                date: c.count_date,
                kind: "جرد",
                journal: c.adjustment_journal,
                journal_number: c.adjustment_journal_number,
                counted: c.counted_amount,
                expected: c.expected_amount,
                difference: c.difference,
              })),
              ...selected.handovers.map((h) => ({
                rowKey: `h-${h.id}`,
                date: h.handover_date,
                kind: `تسليم: ${h.from_employee_name} ← ${h.to_employee_name}`,
                journal: h.adjustment_journal,
                journal_number: h.adjustment_journal_number,
                counted: h.counted_amount,
                expected: h.expected_amount,
                difference: h.difference,
              })),
            ]}
          />
          {journalFor && (
            <JournalEntryCard
              entryId={journalFor}
              title="قيد حركة الصندوق"
              onClose={() => setJournalFor(null)}
            />
          )}
        </Card>
      )}
        </>
      )}
    </div>
  );
}
