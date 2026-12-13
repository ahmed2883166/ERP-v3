import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type PayrollCycle,
  type PayrollRuleSet,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";

const STATUS_LABELS: Record<string, string> = {
  draft: "مسودة",
  calculated: "تم الاحتساب",
  review: "تحت المراجعة",
  approved: "معتمدة",
  posted: "مرحّلة",
  paid: "تم الصرف",
};

const KIND_LABELS: Record<string, string> = {
  earning: "استحقاق",
  deduction: "استقطاع موظف",
  employer_share: "حصة صاحب العمل",
};

function today(): string {
  return todayISO();
}

export default function PayrollPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("hr:create");
  const canPost = hasPerm("hr:post");
  const canApprove = hasPerm("hr:approve");
  const canReverse = hasPerm("hr:reverse");
  const canDelete = hasPerm("hr:delete");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/payroll/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [payAccount, setPayAccount] = useState("");

  const [periodStart, setPeriodStart] = useState("");
  const [periodEnd, setPeriodEnd] = useState("");
  const [paymentDate, setPaymentDate] = useState(today());
  const [ruleSet, setRuleSet] = useState("");

  const cycles = useLoad<PayrollCycle[]>(
    () => hrApi.cycles.list(companyId ?? 0),
    [companyId],
  );
  const ruleSets = useLoad<PayrollRuleSet[]>(
    () => hrApi.ruleSets.list(companyId ?? 0),
    [companyId],
  );
  const treasuryAccounts = useLoad<TreasuryAccount[]>(
    () => apiGet<TreasuryAccount[]>(`/treasury/accounts/?company=${companyId}`),
    [companyId],
  );
  const detail = useLoad<PayrollCycle | null>(
    () => (selectedId ? hrApi.cycles.get(selectedId) : Promise.resolve(null)),
    [selectedId],
  );

  const refreshCycles = async () => {
    cycles.setData(await hrApi.cycles.list(companyId ?? 0));
  };

  const refreshDetail = async () => {
    if (selectedId) detail.setData(await hrApi.cycles.get(selectedId));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    setFormError(null);
    setSaving(true);
    try {
      const created = await hrApi.cycles.create({
        period_start: periodStart,
        period_end: periodEnd,
        payment_date: paymentDate,
        rule_set: ruleSet ? Number(ruleSet) : null,
      });
      setPeriodStart("");
      setPeriodEnd("");
      setRuleSet("");
      await refreshCycles();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/payroll");
      setSelectedId(created.id);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الدورة");
    } finally {
      setSaving(false);
    }
  };

  // إجراءات المرتبات لا رجعة فيها: اعتماد/ترحيل/صرف/عكس — كلها كانت
  // بضغطة واحدة بلا تأكيد، وضغطة خاطئة تنشئ قيدًا أو تصرف خزينة.
  const ACTION_CONFIRM: Record<string, string> = {
    approve: "اعتماد دورة المرتبات؟ بعد الاعتماد لا تعديل على القسائم.",
    post: "ترحيل استحقاق المرتبات؟ سيُنشأ قيد محاسبي لكل فرع.",
    pay: "صرف المرتبات من الخزينة؟ سيُنشأ قيد صرف وحركة خزينة.",
    reverse_payment: "عكس صرف المرتبات؟ سيُردّ الصافي للخزينة بقيد عكسي.",
    reverse_posting: "عكس ترحيل المرتبات؟ سيُعكس قيد الاستحقاق وتعود الدورة معتمدة.",
  };

  const runAction = async (id: number, key: string, fn: () => Promise<unknown>) => {
    if (ACTION_CONFIRM[key] && !window.confirm(ACTION_CONFIRM[key])) return;
    setActionError(null);
    setActing(`${id}:${key}`);
    try {
      await fn();
      await refreshCycles();
      await refreshDetail();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    } finally {
      setActing(null);
    }
  };

  const deleteCycle = async (cycle: PayrollCycle) => {
    if (!window.confirm(`حذف دورة ${cycle.period_start} — ${cycle.period_end}؟`)) return;
    try {
      await hrApi.cycles.remove(cycle.id);
      if (selectedId === cycle.id) setSelectedId(null);
      await refreshCycles();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر حذف الدورة");
    }
  };

  const cycle = detail.data ?? null;

  return (
    <div>
      <PageHeader
        title={isNew ? "دورة مرتبات جديدة" : "دورات المرتبات"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "احتساب ومراجعة واعتماد وترحيل وصرف المرتبات الشهرية"}
      />
      <p className="muted small">
        مسار الدورة: احتساب ← إرسال للمراجعة ← اعتماد ← ترحيل ← صرف.
        عكس الصرف يعيد الدورة لمرحّلة، وعكس الترحيل يعيدها لمعتمدة.
      </p>

      {isNew && canCreate && (
        <Card title="بيانات الدورة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>بداية الفترة *</span>
              <DateInput value={periodStart} onChange={(v) => setPeriodStart(v)} required />
            </label>
            <label className="field">
              <span>نهاية الفترة *</span>
              <DateInput value={periodEnd} onChange={(v) => setPeriodEnd(v)} required />
            </label>
            <label className="field">
              <span>تاريخ الصرف *</span>
              <DateInput value={paymentDate} onChange={(v) => setPaymentDate(v)} required />
            </label>
            <label className="field">
              <span>مجموعة القواعد</span>
              <select value={ruleSet} onChange={(e) => setRuleSet(e.target.value)}>
                <option value="">— بدون مجموعة (قواعد الشركة الافتراضية) —</option>
                {(ruleSets.data ?? []).map((r) => (
                  <option key={r.id} value={String(r.id)}>
                    {r.name} ({r.country}) — من {r.effective_from}
                  </option>
                ))}
              </select>
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الإنشاء…" : "إنشاء الدورة"}
              </button>
              <Link className="btn btn-outline-secondary" to="/hr/payroll">رجوع للقائمة</Link>
            </div>
          </form>
          <ErrorBox message={formError} />
        </Card>
      )}

      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/hr/payroll/new">+ جديد</Link>
        </div>
        <ErrorBox message={actionError} />
        {cycles.loading ? (
          <Loading />
        ) : cycles.error ? (
          <ErrorBox message={cycles.error} />
        ) : (cycles.data ?? []).length === 0 ? (
          <p className="muted">لا توجد دورات مرتبات بعد.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الفترة</th>
                  <th>تاريخ الصرف</th>
                  <th>الحالة</th>
                  <th>إجراءات</th>
                </tr>
              </thead>
              <tbody>
                {(cycles.data ?? []).map((c) => (
                  <tr key={c.id} className={selectedId === c.id ? "row-selected" : undefined}>
                    <td>
                      {/* كل تاريخ وحدة لا تتجزأ، والالتفاف عند الشرطة فقط:
                          لا يُكسر «31/12/2026» في منتصفه على شاشة ٣٩٠. */}
                      <span className="nowrap">{fmtDateDMY(c.period_start)}</span>
                      {" — "}
                      <span className="nowrap">{fmtDateDMY(c.period_end)}</span>
                    </td>
                    <td className="nowrap">{fmtDateDMY(c.payment_date)}</td>
                    <td>{c.status_display ?? STATUS_LABELS[c.status] ?? c.status}</td>
                    <td>
                      <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => setSelectedId(c.id)}>
                        التفاصيل
                      </button>{" "}
                      {canDelete && c.status === "draft" && (
                        <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void deleteCycle(c)}>
                          حذف
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selectedId && cycle && (
        <Card title={`تفاصيل الدورة ${cycle.period_start} — ${cycle.period_end} (${cycle.status_display ?? STATUS_LABELS[cycle.status] ?? cycle.status})`}>
          {detail.loading ? (
            <Loading />
          ) : detail.error ? (
            <ErrorBox message={detail.error} />
          ) : (
            <>
              <div className="form-actions">
                {canPost && (cycle.status === "draft" || cycle.status === "calculated" || cycle.status === "review") && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={acting === `${cycle.id}:calculate`}
                    onClick={() => void runAction(cycle.id, "calculate", () => hrApi.cycles.calculate(cycle.id))}
                  >
                    {acting === `${cycle.id}:calculate` ? "جارٍ الاحتساب…" : "احتساب"}
                  </button>
                )}
                {canPost && cycle.status === "calculated" && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={acting === `${cycle.id}:review`}
                    onClick={() => void runAction(cycle.id, "review", () => hrApi.cycles.sendToReview(cycle.id))}
                  >
                    إرسال للمراجعة
                  </button>
                )}
                {canApprove && cycle.status === "review" && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={acting === `${cycle.id}:approve`}
                    onClick={() => void runAction(cycle.id, "approve", () => hrApi.cycles.approve(cycle.id))}
                  >
                    اعتماد
                  </button>
                )}
                {canPost && cycle.status === "approved" && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={acting === `${cycle.id}:post`}
                    onClick={() => void runAction(cycle.id, "post", () => hrApi.cycles.post(cycle.id))}
                  >
                    ترحيل
                  </button>
                )}
                {canReverse && cycle.status === "paid" && (
                  <button
                    type="button"
                    className="btn btn-outline-danger"
                    disabled={acting === `${cycle.id}:reverse_payment`}
                    onClick={() => void runAction(cycle.id, "reverse_payment", () => hrApi.cycles.reversePayment(cycle.id))}
                  >
                    عكس الصرف
                  </button>
                )}
                {canReverse && cycle.status === "posted" && (
                  <button
                    type="button"
                    className="btn btn-outline-danger"
                    disabled={acting === `${cycle.id}:reverse_posting`}
                    onClick={() => void runAction(cycle.id, "reverse_posting", () => hrApi.cycles.reversePosting(cycle.id))}
                  >
                    عكس الترحيل
                  </button>
                )}
              </div>

              {canPost && cycle.status === "posted" && (
                <form
                  className="form-grid"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!payAccount) return;
                    void runAction(cycle.id, "pay", () => hrApi.cycles.pay(cycle.id, Number(payAccount)));
                  }}
                >
                  <label className="field">
                    <span>حساب الخزينة للصرف *</span>
                    <select value={payAccount} onChange={(e) => setPayAccount(e.target.value)} required>
                      <option value="">— اختر حساب الخزينة —</option>
                      {(treasuryAccounts.data ?? []).map((a) => (
                        <option key={a.id} value={String(a.id)}>
                          {a.name} ({a.kind}) — الرصيد {fmtMoney(a.current_balance)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="form-actions">
                    <button className="btn btn-primary" type="submit" disabled={acting === `${cycle.id}:pay`}>
                      {acting === `${cycle.id}:pay` ? "جارٍ الصرف…" : "صرف"}
                    </button>
                  </div>
                </form>
              )}

              <ErrorBox message={actionError} />

              <h3 className="card-subtitle">نتائج الاحتساب</h3>
              {(cycle.results ?? []).length === 0 ? (
                <p className="muted">لم يُحتسب بعد — اضغط «احتساب» لعرض نتائج الموظفين.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الموظف</th>
                        <th>الأساسي</th>
                        <th>الاستحقاقات</th>
                        <th>الاستقطاعات</th>
                        <th>حصة صاحب العمل</th>
                        <th>صافي المستحق</th>
                        <th>تكلفة الشركة</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {(cycle.results ?? []).map((r) => (
                        <Fragment key={r.id}>
                          <tr>
                            <td>{r.employee_code} — {r.employee_name}</td>
                            <td>{fmtMoney(r.basic_salary_snapshot)}</td>
                            <td>{fmtMoney(r.earnings_total)}</td>
                            <td>{fmtMoney(r.employee_deductions_total)}</td>
                            <td>{fmtMoney(r.employer_share_total)}</td>
                            <td>{fmtMoney(r.net_pay)}</td>
                            <td>{fmtMoney(r.company_cost)}</td>
                            <td>
                              <button
                                type="button"
                                className="btn btn-sm btn-outline-secondary"
                                onClick={() => setExpanded((prev) => ({ ...prev, [r.id]: !prev[r.id] }))}
                              >
                                {expanded[r.id] ? "إخفاء التفاصيل" : "التفاصيل"}
                              </button>
                            </td>
                          </tr>
                          {expanded[r.id] && (
                            <tr>
                              <td colSpan={8}>
                                <table className="table">
                                  <thead>
                                    <tr>
                                      <th>العنصر</th>
                                      <th>النوع</th>
                                      <th>المبلغ</th>
                                      <th>ملاحظة</th>
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {(r.lines ?? []).map((line) => (
                                      <tr key={line.id}>
                                        <td>{line.code_snapshot} — {line.name_snapshot}</td>
                                        <td>{KIND_LABELS[line.kind_snapshot] ?? line.kind_snapshot}</td>
                                        <td>{fmtMoney(line.amount)}</td>
                                        <td>{line.display_only ? "عرض فقط" : "—"}</td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </Card>
      )}
        </>
      )}
    </div>
  );
}
