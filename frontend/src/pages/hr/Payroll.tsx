import { Fragment, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type PayrollCycle,
  type PayrollPreview,
  type PayrollRuleSet,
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
  DataTable,
} from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { RowActions } from "../../components/RowActions";
import { labelOfStatus } from "../../labels";

const STATUS_LABELS: Record<string, string> = {
  draft: "مسودة",
  calculated: "تم الاحتساب",
  review: "تحت المراجعة",
  approved: "معتمدة",
  posted: "مرحّلة",
  paid: "تم الصرف",
};

/** لون شارة حالة الدورة: مسودة رمادي، احتساب/مرحّلة أزرق، مراجعة كهرماني،
 *  معتمدة/مصروفة أخضر — نفس دلالات شارات المستندات في البرنامج. */
const STATUS_TONE: Record<string, BadgeTone> = {
  draft: "grey",
  calculated: "blue",
  review: "amber",
  approved: "green",
  posted: "blue",
  paid: "green",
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
  const companyWide = hasPerm("core:branch_all");
  const canCreate = hasPerm("hr:create") && companyWide;
  const canPost = hasPerm("hr:post") && companyWide;
  const canApprove = hasPerm("hr:approve") && companyWide;
  const canReverse = hasPerm("hr:reverse") && companyWide;
  const canDelete = hasPerm("hr:delete") && companyWide;
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/payroll/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState<string | null>(null);
  const [preview, setPreview] = useState<PayrollPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [payAccount, setPayAccount] = useState("");

  const runPreview = async (cycleId: number) => {
    setPreviewError(null);
    setActing(`${cycleId}:preview`);
    try {
      setPreview(await hrApi.cycles.preview(cycleId));
    } catch (err) {
      setPreview(null);
      setPreviewError(err instanceof Error ? err.message : "تعذّر تنفيذ المعاينة");
    } finally {
      setActing(null);
    }
  };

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
  // حزمة التأمينات المختارة: تنبيهها (قواعد قديمة أو حزمة منتهية) يظهر على
  // شاشة الرواتب نفسها، لأن الحساب يكمل ولا يجوز أن يمرّ الرقم بلا تفسير.
  const selectedRuleSet = (ruleSets.data ?? []).find((r) => String(r.id) === ruleSet);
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
    if (!canCreate) return;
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
    if (!canDelete) return;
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
            {selectedRuleSet?.insurance_pack_warning ? (
              <div className="alert alert-warning" role="status">{selectedRuleSet.insurance_pack_warning}</div>
            ) : null}
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الإنشاء…" : "إنشاء الدورة"}
              </Button>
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
          <CreateLink className="btn btn-primary" to="/hr/payroll/new">+ جديد</CreateLink>
        </div>
        <ErrorBox message={actionError} />
        {cycles.loading ? (
          <Loading />
        ) : cycles.error ? (
          <ErrorBox message={cycles.error} />
        ) : (cycles.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد دورات مرتبات بعد." />
        ) : (
          <DataTable
            columns={[
              {
                key: "c1",
                header: "الفترة",
                render: (c) => (
                  <>{/* كل تاريخ وحدة لا تتجزأ، والالتفاف عند الشرطة فقط:
                      لا يُكسر «31/12/2026» في منتصفه على شاشة ٣٩٠. */}<span className="nowrap">{fmtDateDMY(c.period_start)}</span>{" — "}<span className="nowrap">{fmtDateDMY(c.period_end)}</span></>
                ),
              },
              {
                key: "c2",
                header: "تاريخ الصرف",
                className: "nowrap",
                render: (c) => fmtDateDMY(c.payment_date),
              },
              {
                key: "c3",
                header: "الحالة",
                render: (c) => (
                  <StatusBadge tone={STATUS_TONE[c.status] ?? "grey"} dot>
                    {c.status_display ?? labelOfStatus(STATUS_LABELS, c.status)}
                  </StatusBadge>
                ),
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (c) => (
                  <RowActions
                    primary={
                      <Button variant="outline-secondary" size="sm" type="button" onClick={() => setSelectedId(c.id)}>
                        التفاصيل
                      </Button>
                    }
                  >
                    {canDelete && c.status === "draft" && (
                      <Button variant="outline-danger" size="sm" type="button" onClick={() => void deleteCycle(c)}>
                        حذف
                      </Button>
                    )}
                  </RowActions>
                ),
              },
            ]}
            rows={cycles.data ?? []}
            rowKey={(c) => c.id}
            rowClassName={(c) => selectedId === c.id ? "row-selected" : undefined}
/>
        )}
      </Card>

      {selectedId && cycle && (
        <Card title={`تفاصيل الدورة ${cycle.period_start} — ${cycle.period_end} (${cycle.status_display ?? labelOfStatus(STATUS_LABELS, cycle.status)})`}>
          {detail.loading ? (
            <Loading />
          ) : detail.error ? (
            <ErrorBox message={detail.error} />
          ) : (
            <>
              <div className="form-actions">
                {canPost && (cycle.status === "draft" || cycle.status === "calculated" || cycle.status === "review") && (
                  <Button variant="primary" type="button" disabled={acting === `${cycle.id}:calculate`} onClick={() => {
                    // مصر-٥: حزمة تأمينات منتهية = الاحتساب بأرقام سنة
                    // سابقة. لا يمر صامتًا: تأكيد صريح يُرسَل للخادم
                    // ويُسجَّل في التدقيق، أو إلغاء الاحتساب.
                    const packWarning = (ruleSets.data ?? []).find((r) => r.id === cycle.rule_set)?.insurance_pack_warning;
                    const carriedForward = Boolean(packWarning && packWarning.includes("منتهية"));
                    if (carriedForward && !window.confirm(`${packWarning}\n\nأكّد الاحتساب بأرقام السنة السابقة؟ سيُسجَّل تأكيدك في سجل التدقيق.`)) return;
                    void runAction(cycle.id, "calculate", () => hrApi.cycles.calculate(cycle.id, carriedForward));
                  }}
                  >
                    {acting === `${cycle.id}:calculate` ? "جارٍ الاحتساب…" : "احتساب"}
                  </Button>
                )}
                {(cycle.status === "draft" || cycle.status === "calculated" || cycle.status === "review") && (
                  <Button
                    variant="outline-secondary"
                    type="button"
                    disabled={acting === `${cycle.id}:preview`}
                    onClick={() => void runPreview(cycle.id)}
                  >
                    {acting === `${cycle.id}:preview` ? "جارٍ الحساب…" : "معاينة بدون حفظ"}
                  </Button>
                )}
                {canPost && cycle.status === "calculated" && (
                  <Button variant="primary" type="button" disabled={acting === `${cycle.id}:review`} onClick={() => void runAction(cycle.id, "review", () => hrApi.cycles.sendToReview(cycle.id))}
                  >
                    إرسال للمراجعة
                  </Button>
                )}
                {canApprove && cycle.status === "review" && (
                  <Button variant="primary" type="button" disabled={acting === `${cycle.id}:approve`} onClick={() => void runAction(cycle.id, "approve", () => hrApi.cycles.approve(cycle.id))}
                  >
                    اعتماد
                  </Button>
                )}
                {canPost && cycle.status === "approved" && (
                  <Button variant="primary" type="button" disabled={acting === `${cycle.id}:post`} onClick={() => void runAction(cycle.id, "post", () => hrApi.cycles.post(cycle.id))}
                  >
                    ترحيل
                  </Button>
                )}
                {canReverse && cycle.status === "paid" && (
                  <Button variant="outline-danger" type="button" disabled={acting === `${cycle.id}:reverse_payment`} onClick={() => void runAction(cycle.id, "reverse_payment", () => hrApi.cycles.reversePayment(cycle.id))}
                  >
                    عكس الصرف
                  </Button>
                )}
                {canReverse && cycle.status === "posted" && (
                  <Button variant="outline-danger" type="button" disabled={acting === `${cycle.id}:reverse_posting`} onClick={() => void runAction(cycle.id, "reverse_posting", () => hrApi.cycles.reversePosting(cycle.id))}
                  >
                    عكس الترحيل
                  </Button>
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
                    <Button variant="primary" type="submit" disabled={acting === `${cycle.id}:pay`}>
                      {acting === `${cycle.id}:pay` ? "جارٍ الصرف…" : "صرف"}
                    </Button>
                  </div>
                </form>
              )}

              <ErrorBox message={actionError} />

              <ErrorBox message={previewError} />
              {preview && (
                <>
                  <h3 className="card-subtitle">معاينة بدون حفظ</h3>
                  <div className="success-box" role="status">
                    أرقام المعاينة من نفس محرك الاحتساب ولم تُحفظ: لا نتائج ولا اعتماد. اضغط «احتساب» لتثبيتها.
                  </div>
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th style={{ minWidth: "13rem" }}>الموظف</th>
                          <th className="num">الأساسي</th>
                          <th className="num">الاستحقاقات</th>
                          <th className="num">الاستقطاعات</th>
                          <th className="num">الصافي</th>
                          <th className="num">تكلفة الشركة</th>
                        </tr>
                      </thead>
                      <tbody>
                        {preview.employees.map((row) => (
                          <tr key={row.employee}>
                            <td>{row.code} — {row.name}</td>
                            <td className="num">{fmtMoney(row.basic_salary)}</td>
                            <td className="num">{fmtMoney(row.earnings)}</td>
                            <td className="num">{fmtMoney(row.deductions)}</td>
                            <td className="num">{fmtMoney(row.net_pay)}</td>
                            <td className="num">{fmtMoney(row.company_cost)}</td>
                          </tr>
                        ))}
                        <tr>
                          <th>الإجمالي ({preview.employees.length} موظف)</th>
                          <th className="num">{fmtMoney(preview.totals.basic_salary)}</th>
                          <th className="num">{fmtMoney(preview.totals.earnings)}</th>
                          <th className="num">{fmtMoney(preview.totals.deductions)}</th>
                          <th className="num">{fmtMoney(preview.totals.net_pay)}</th>
                          <th className="num">{fmtMoney(preview.totals.company_cost)}</th>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </>
              )}

              <h3 className="card-subtitle">نتائج الاحتساب</h3>
              {(cycle.results ?? []).length === 0 ? (
                <p className="muted">لم يُحتسب بعد — اضغط «احتساب» لعرض نتائج الموظفين.</p>
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>الموظف</th>
                        <th className="num">الأساسي</th>
                        <th className="num">الاستحقاقات</th>
                        <th className="num">الاستقطاعات</th>
                        <th className="num">حصة صاحب العمل</th>
                        <th className="num">صافي المستحق</th>
                        <th className="num">تكلفة الشركة</th>
                        <th>إجراءات</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(cycle.results ?? []).map((r) => (
                        <Fragment key={r.id}>
                          <tr>
                            <td>
                              {r.employee_code} — {r.employee_name}
                              {r.pack_note ? <div className="muted small">{r.pack_note}</div> : null}
                            </td>
                            <td className="num">{fmtMoney(r.basic_salary_snapshot)}</td>
                            <td className="num">{fmtMoney(r.earnings_total)}</td>
                            <td className="num">{fmtMoney(r.employee_deductions_total)}</td>
                            <td className="num">{fmtMoney(r.employer_share_total)}</td>
                            <td className="num">{fmtMoney(r.net_pay)}</td>
                            <td className="num">{fmtMoney(r.company_cost)}</td>
                            <td>
                              <Button variant="outline-secondary" size="sm" type="button" onClick={() => setExpanded((prev) => ({ ...prev, [r.id]: !prev[r.id] }))}
                              >
                                {expanded[r.id] ? "إخفاء التفاصيل" : "التفاصيل"}
                              </Button>
                            </td>
                          </tr>
                          {expanded[r.id] && (
                            <tr>
                              <td colSpan={8}>
                                <DataTable
                                  columns={[
                                    {
                                      key: "c1",
                                      header: "العنصر",
                                      render: (line) => <>{line.code_snapshot} — {line.name_snapshot}</>,
                                    },
                                    {
                                      key: "c2",
                                      header: "النوع",
                                      render: (line) => KIND_LABELS[line.kind_snapshot] ?? line.kind_snapshot,
                                    },
                                    {
                                      key: "c3",
                                      header: "المبلغ",
                                      numeric: true,
                                      render: (line) => fmtMoney(line.amount),
                                    },
                                    {
                                      key: "c4",
                                      header: "ملاحظة",
                                      render: (line) => line.display_only ? "عرض فقط" : "—",
                                    },
                                  ]}
                                  rows={r.lines ?? []}
                                  rowKey={(line) => line.id}
/>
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
