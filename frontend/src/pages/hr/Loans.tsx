import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Account,
  type Employee,
  type EmployeeLoan,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import {
  Card,
  CreateLink,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
  type BadgeTone,
} from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";
import { RowActions } from "../../components/RowActions";
import { TableEmpty } from "../../components/TableEmpty";

const STATUS_LABELS: Record<string, string> = {
  active: "نشطة",
  settled: "مُسددة",
  cancelled: "ملغاة",
};

/** شيبس فلتر الحالة — نفس تسميات الجدول. */
const STATUS_OPTIONS = [
  { value: "active", label: "نشطة" },
  { value: "settled", label: "مُسددة" },
  { value: "cancelled", label: "ملغاة" },
];

/** لون شارة حالة السلفة: زرقاء للنشطة، خضراء للمُسددة، رمادية للملغاة. */
const STATUS_TONE: Record<string, BadgeTone> = {
  active: "blue",
  settled: "green",
  cancelled: "grey",
};


function today(): string {
  return todayISO();
}

export default function LoansPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("hr:create");
  const canPost = hasPerm("hr:post");
  const canDelete = hasPerm("hr:delete");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/loans/new"));
  const navigate = useNavigate();

  const [filterEmployee, setFilterEmployee] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [disbursing, setDisbursing] = useState<number | null>(null);
  const [cancelling, setCancelling] = useState<number | null>(null);
  const [disburseAccount, setDisburseAccount] = useState<Record<number, string>>({});

  const [employee, setEmployee] = useState("");
  const [reference, setReference] = useState("");
  const [issueDate, setIssueDate] = useState(today());
  const [principal, setPrincipal] = useState("");
  const [installmentCount, setInstallmentCount] = useState("");
  const [installmentAmount, setInstallmentAmount] = useState("");
  const [receivableAccount, setReceivableAccount] = useState("");
  const [notes, setNotes] = useState("");

  const employees = useLoad<Employee[]>(
    () => hrApi.employees.list(companyId ?? 0),
    [companyId],
  );
  const loans = useLoad<EmployeeLoan[]>(
    () =>
      hrApi.loans.list({
        employee: filterEmployee || undefined,
      }),
    [filterEmployee],
  );
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const glAccounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId}`),
    [companyId],
  );

  const refresh = async () => {
    loans.setData(
      await hrApi.loans.list({ employee: filterEmployee || undefined }),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      await hrApi.loans.create({
        employee: Number(employee),
        reference,
        issue_date: issueDate,
        principal: Number(principal),
        installment_count: Number(installmentCount),
        installment_amount: Number(installmentAmount),
        receivable_account: receivableAccount ? Number(receivableAccount) : null,
        notes: notes || "",
      });
      setReference("");
      setPrincipal("");
      setInstallmentCount("");
      setInstallmentAmount("");
      setReceivableAccount("");
      setNotes("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/loans");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ السلفة");
    } finally {
      setSaving(false);
    }
  };

  // إلغاء الصرف: عكس حركة الخزينة وقيدها وإلغاء الأقساط غير المخصومة.
  const cancelDisbursement = async (loan: EmployeeLoan) => {
    if (
      !window.confirm(
        `إلغاء صرف السلفة ${loan.reference}؟ سيُعكس قيد الصرف وحركة الخزينة وتُلغى أقساطها غير المخصومة.`,
      )
    )
      return;
    setFormError(null);
    setSuccess(null);
    setCancelling(loan.id);
    try {
      await hrApi.loans.cancelDisbursement(loan.id);
      setSuccess(`أُلغي صرف السلفة ${loan.reference} — عُكس القيد ورُدّ النقد للخزينة.`);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إلغاء الصرف");
    } finally {
      setCancelling(null);
    }
  };

  const disburse = async (loan: EmployeeLoan) => {
    const accountId = disburseAccount[loan.id];
    if (!accountId) {
      setFormError("اختر حساب الخزينة لصرف السلفة أولًا.");
      return;
    }
    if (!window.confirm(`صرف السلفة ${loan.reference} من الخزينة وإنشاء أقساطها؟`)) return;
    setFormError(null);
    setSuccess(null);
    setDisbursing(loan.id);
    try {
      const res = await hrApi.loans.disburse(loan.id, Number(accountId));
      setSuccess(`تم صرف السلفة ${loan.reference} وإنشاء ${res.installments_created} قسطًا.`);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر صرف السلفة");
    } finally {
      setDisbursing(null);
    }
  };

  const remove = async (loan: EmployeeLoan) => {
    if (!window.confirm(`حذف سلفة ${loan.reference} للموظف ${loan.employee_name ?? loan.employee}؟`)) return;
    try {
      await hrApi.loans.remove(loan.id);
      await refresh();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حذف السلفة");
    }
  };

  // بحث وفلتر حالة على العميل — الخادم يفلتر بالموظف فقط.
  const rows = (loans.data ?? []).filter((loan) => {
    if (statusFilter && (loan.status ?? "") !== statusFilter) return false;
    const needle = search.trim();
    if (!needle) return true;
    return loan.reference.includes(needle) || (loan.employee_name ?? "").includes(needle);
  });

  return (
    <div>
      <PageHeader
        title={isNew ? "سلفة جديدة" : "سلف الموظفين"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "سلف تُصرف من الخزينة وتُسدد بأقساط شهرية تُخصم من المرتب"}
      />
      {success && <div className="success-box">{success}</div>}

      {isNew && canCreate && (
        <Card title="بيانات السلفة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>الموظف *</span>
              <select value={employee} onChange={(e) => setEmployee(e.target.value)} required>
                <option value="">— اختر الموظف —</option>
                {(employees.data ?? []).map((emp) => (
                  <option key={emp.id} value={String(emp.id)}>
                    {emp.code} — {emp.full_name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>المرجع *</span>
              <input value={reference} onChange={(e) => setReference(e.target.value)} required />
            </label>
            <label className="field">
              <span>تاريخ الصرف *</span>
              <DateInput value={issueDate} onChange={(v) => setIssueDate(v)} required />
            </label>
            <label className="field">
              <span>أصل السلفة *</span>
              <input type="number" step="0.01" min="0.01" value={principal} onChange={(e) => setPrincipal(e.target.value)} required />
            </label>
            <label className="field">
              <span>عدد الأقساط *</span>
              <input type="number" min="1" value={installmentCount} onChange={(e) => setInstallmentCount(e.target.value)} required />
            </label>
            <label className="field">
              <span>قيمة القسط *</span>
              <input type="number" step="0.01" min="0.01" value={installmentAmount} onChange={(e) => setInstallmentAmount(e.target.value)} required />
            </label>
            <label className="field">
              <span>حساب السلف المستحقة (دفتر الأستاذ)</span>
              <select value={receivableAccount} onChange={(e) => setReceivableAccount(e.target.value)}>
                <option value="">— بدون حساب —</option>
                {(glAccounts.data ?? []).map((a) => (
                  <option key={a.id} value={String(a.id)}>
                    {a.code} — {a.name_ar}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>ملاحظات</span>
              <input value={notes} onChange={(e) => setNotes(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ السلفة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/hr/loans">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/loans/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث بالمرجع أو اسم الموظف…"
          statusOptions={STATUS_OPTIONS}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          count={rows.length}
          onClear={() => {
            setSearch("");
            setStatusFilter("");
            setFilterEmployee("");
          }}
          extra={
            <select
              aria-label="فلتر الموظف"
              value={filterEmployee}
              onChange={(e) => setFilterEmployee(e.target.value)}
              style={{ maxWidth: "14rem" }}
            >
              <option value="">كل الموظفين</option>
              {(employees.data ?? []).map((emp) => (
                <option key={emp.id} value={String(emp.id)}>
                  {emp.code} — {emp.full_name_ar}
                </option>
              ))}
            </select>
          }
        />
        {loans.loading ? (
          <Loading />
        ) : loans.error ? (
          <ErrorBox message={loans.error} />
        ) : (loans.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد سلف بعد." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>المرجع</th>
                  <th>الموظف</th>
                  <th>التاريخ</th>
                  <th className="num">الأصل</th>
                  <th className="num">الأقساط</th>
                  <th className="num">الرصيد المستحق</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && <TableEmpty colSpan={8} text="لا توجد سلف مطابقة للفلاتر." />}
                {rows.map((loan) => (
                  <tr key={loan.id}>
                    <td>{loan.reference}</td>
                    <td>{loan.employee_name ?? loan.employee}</td>
                    <td className="nowrap">{fmtDateDMY(loan.issue_date)}</td>
                    <td className="num">{fmtMoney(loan.principal)}</td>
                    <td className="num">
                      {loan.installment_count} × {fmtMoney(loan.installment_amount)}
                    </td>
                    <td className="num">{fmtMoney(loan.outstanding_balance ?? loan.principal)}</td>
                    <td>
                      <StatusBadge tone={STATUS_TONE[loan.status ?? ""] ?? "grey"} dot>
                        {STATUS_LABELS[loan.status ?? ""] ?? loan.status ?? "—"}
                      </StatusBadge>
                    </td>
                    <td className="row-actions">
                      <RowActions
                        primary={
                          canPost && !loan.disbursed_at ? (
                            <span className="inline-pay">
                              <select
                                value={disburseAccount[loan.id] ?? ""}
                                onChange={(e) =>
                                  setDisburseAccount((prev) => ({ ...prev, [loan.id]: e.target.value }))
                                }
                                aria-label="حساب الخزينة للصرف"
                              >
                                <option value="">— حساب الخزينة —</option>
                                {(treasuryAccounts.data ?? []).map((a) => (
                                  <option key={a.id} value={String(a.id)}>
                                    {a.name}
                                  </option>
                                ))}
                              </select>{" "}
                              <Button
                                variant="primary"
                                size="sm"
                                type="button"
                                disabled={disbursing === loan.id}
                                onClick={() => void disburse(loan)}
                              >
                                {disbursing === loan.id ? "جارٍ الصرف…" : "صرف"}
                              </Button>
                            </span>
                          ) : loan.disbursed_at ? (
                            <span className="muted small">تم الصرف</span>
                          ) : undefined
                        }
                      >
                        {canPost && loan.disbursed_at && loan.status !== "cancelled" && loan.status !== "settled" && (
                          <Button
                            variant="outline-danger"
                            size="sm"
                            type="button"
                            disabled={cancelling === loan.id}
                            onClick={() => void cancelDisbursement(loan)}
                          >
                            {cancelling === loan.id ? "جارٍ الإلغاء…" : "إلغاء الصرف"}
                          </Button>
                        )}
                        {canDelete && (
                          <Button variant="outline-danger" size="sm" type="button" onClick={() => void remove(loan)}>
                            حذف
                          </Button>
                        )}
                      </RowActions>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
