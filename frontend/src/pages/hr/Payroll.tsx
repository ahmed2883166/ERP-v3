// ══ تابات دورة المرتبات (٢٩/١٢/٢٠٢٦) — مبنية على main c6ab9684 ══
// الاحتساب (احتساب · معاينة · إرسال للمراجعة · اعتماد · إرجاع لمسودة · النتائج)
// البنود (إجمالي كل بند + بنود الموظفين + إلغاء خصم جزاء)
// الصرف (ملخص المبالغ · ترحيل · عكس ترحيل · عكس صرف · عرض القيد هنا · الصرف
// الجزئي بالمبلغ والتاريخ والمتبقي).
// كل حاجة كانت في الشاشة قبل التابات موجودة زي ما هي — الترتيب بس اتقسّم.
import { useMemo, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  hrApi,
  type PayrollCycle,
  type PayrollPreview,
  type Employee,
  type PayrollResult,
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
import { JournalEntryCard } from "../../components/JournalEntryCard";
import {
  EMPLOYEE_NAME_WIDTH,
  employeeMap,
  hireDateOf,
  serialMap,
  sortByHireDate,
} from "./employeeTable";

/** الحالات اللي ينفع ترجع لمسودة: كل ما بعد الاحتساب وقبل الصرف. */
const REVERTIBLE = new Set(["calculated", "review", "approved", "posted", "paid"]);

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
  // الدورة اللي قيدها مفتوح على الشاشة (قاعدة ٢٧ ديسمبر).
  const [journalCycle, setJournalCycle] = useState<number | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyWide = hasPerm("core:branch_all");
  const canCreate = hasPerm("hr:create") && companyWide;
  const canPost = hasPerm("hr:post") && companyWide;
  const canApprove = hasPerm("hr:approve") && companyWide;
  const canReverse = hasPerm("hr:reverse") && companyWide;
  // قيود الدورة تُفتح في شاشة قيود اليومية، فتحتاج صلاحية عرض الحسابات.
  const canViewJournals = hasPerm("accounting:view");
  const canDelete = hasPerm("hr:delete") && companyWide;
  const companyId = companyIdOf(user);
  // تاريخ التعيين وعمود المسلسل (طلب أحمد ٧:٢٢ م): جداول المرتبات تعرض
  // الموظف بالاسم وحده، بمسلسل، وتاريخ التعيين، ومرتّبة بالأقدم أولًا.
  const employees = useLoad<Employee[]>(
    () => apiGet(`/hr/employees/?company=${companyId}`),
    [companyId],
  );
  const employeesById = useMemo(
    () => employeeMap(employees.data ?? undefined),
    [employees.data],
  );
  const hireDateFor = (employeeId?: number) => hireDateOf(employeesById.get(Number(employeeId)));
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/payroll/new"));
  const navigate = useNavigate();

  // فلتر الحالة (طلب أحمد ٢٨/١٢): دورات المرتبات كانت بلا أي فلتر حالة.
  const [statusFilter, setStatusFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState<string | null>(null);
  const [preview, setPreview] = useState<PayrollPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const [payAccount, setPayAccount] = useState("");
  // تابات دورة المرتبات (قرار أحمد ٢٩/١٢): الاحتساب · البنود · الصرف —
  // كل تاب بشغله، بدل صفحة واحدة طويلة فيها كل حاجة مع بعض.
  const [cycleTab, setCycleTab] = useState<"calc" | "lines" | "pay">("calc");
  // قايمة الفترات تحت الكشف (طلب أحمد ٧:٤٦ م): عنوان ظاهر وعدد، وتفتح وتتقفل.
  const [periodsOpen, setPeriodsOpen] = useState(false);
  // صرف جزئي (قرار أحمد ٢٨/١٢): مبلغ وتاريخ لكل دفعة، والفاضي = المتبقي.
  const [payAmount, setPayAmount] = useState("");
  const [payDate, setPayDate] = useState(today());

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
  // المتبقي على الدورة المفتوحة: زر الصرف يقول كام فاضل، والدفعات السابقة تبان.
  const payStatus = useLoad(
    () => (selectedId ? hrApi.cycles.paymentStatus(selectedId) : Promise.resolve(null)),
    [selectedId, cycles.data],
  );

  const refreshCycles = async () => {
    cycles.setData(await hrApi.cycles.list(companyId ?? 0));
  };

  const refreshDetail = async () => {
    if (selectedId) detail.setData(await hrApi.cycles.get(selectedId));
  };

  /** إلغاء خصم جزاء من الدورة: يُشال من المرتب ويبقى في سجل الجزاء. */
  const dismissDisciplinaryLine = async (lineId: number) => {
    if (!selectedId) return;
    setActionError(null);
    setActing(`line:${lineId}`);
    try {
      await apiPost(`/hr/payroll-cycles/${selectedId}/dismiss-disciplinary/`, { line: lineId });
      await refreshDetail();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر إلغاء الخصم");
    } finally {
      setActing(null);
    }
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
  // بنود الدورة مسطّحة: كل سطر بموظفه، وإجمالي لكل بند على حدة —
  // تاب «البنود» بيقرأ من الاتنين دول، وتاب «الصرف» من إجماليات النتائج.
  type ResultLine = {
    id: number;
    code_snapshot: string;
    name_snapshot: string;
    kind_snapshot: string;
    amount: string;
    display_only?: boolean;
    disciplinary?: number | null;
  };
  type ResultRow = {
    id: number;
    employee_code: string;
    employee_name: string;
    earnings_total?: string;
    employee_deductions_total?: string;
    employer_share_total?: string;
    net_pay?: string;
    company_cost?: string;
    lines?: ResultLine[];
  };
  const resultRows = ((cycle?.results ?? []) as unknown) as ResultRow[];
  const sortedPreviewRows = useMemo(
    () => sortByHireDate(preview?.employees ?? [], (row) => hireDateFor(row.employee)),
    [preview, employeesById],
  );
  const sortedResultRows = useMemo(
    () =>
      sortByHireDate(
        ((cycle?.results ?? []) as PayrollResult[]),
        (row) => hireDateFor(row.employee),
      ),
    [cycle, employeesById],
  );
  const previewSerials = useMemo(
    () => serialMap(sortedPreviewRows, (row) => row.employee),
    [sortedPreviewRows],
  );
  const resultSerials = useMemo(
    () => serialMap(sortedResultRows, (row) => row.id),
    [sortedResultRows],
  );

  const allLines = resultRows.flatMap((row) =>
    (row.lines ?? []).map((line) => ({
      ...line,
      employee_code: row.employee_code,
      employee_name: row.employee_name,
      resultId: row.id,
    })),
  );
  const summaryMap = new Map<
    string,
    { key: string; code: string; name: string; kind: string; amount: number; employees: Set<number> }
  >();
  for (const line of allLines) {
    const key = `${line.code_snapshot}|${line.kind_snapshot}`;
    const entry =
      summaryMap.get(key) ??
      {
        key,
        code: line.code_snapshot,
        name: line.name_snapshot,
        kind: line.kind_snapshot,
        amount: 0,
        employees: new Set<number>(),
      };
    entry.amount += Number(line.amount ?? 0);
    entry.employees.add(line.resultId);
    summaryMap.set(key, entry);
  }
  const linesSummary = Array.from(summaryMap.values()).sort((a, b) => b.amount - a.amount);
  const payTotals = resultRows.reduce(
    (acc, row) => ({
      earnings: acc.earnings + Number(row.earnings_total ?? 0),
      deductions: acc.deductions + Number(row.employee_deductions_total ?? 0),
      net: acc.net + Number(row.net_pay ?? 0),
      employer: acc.employer + Number(row.employer_share_total ?? 0),
      cost: acc.cost + Number(row.company_cost ?? 0),
    }),
    { earnings: 0, deductions: 0, net: 0, employer: 0, cost: 0 },
  );

  const statusOptions = Array.from(
    new Set((cycles.data ?? []).map((row) => String(row.status ?? "").toUpperCase()).filter(Boolean)),
  ).map((value) => ({
    value,
    label: STATUS_LABELS[value.toLowerCase()] ?? labelOfStatus(STATUS_LABELS, value.toLowerCase()),
  }));
  const periodRows = (cycles.data ?? []).filter((row) =>
    statusFilter ? String(row.status ?? "").toUpperCase() === statusFilter.toUpperCase() : true,
  );

  return (
    <div>
      <PageHeader
        title={isNew ? "كشف مرتب جديد" : "كشوف المرتبات"}
        subtitle={isNew ? "املأ البيانات واحفظ، ترجع للقائمة تلقائيًا" : "احتساب ومراجعة واعتماد وترحيل وصرف المرتبات الشهرية"}
      />
      <p className="muted small">
        مسار الكشف: احتساب ← إرسال للمراجعة ← اعتماد ← ترحيل ← صرف.
        عكس الصرف يعيد الكشف لمرحّلة، وعكس الترحيل يعيده لمعتمدة.
      </p>

      {isNew && canCreate && (
        <Card title="بيانات الكشف">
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
      {selectedId && cycle && (
        <Card title={`تفاصيل كشف المرتب ${cycle.period_start} — ${cycle.period_end} (${cycle.status_display ?? labelOfStatus(STATUS_LABELS, cycle.status)})`}>
          {detail.loading ? (
            <Loading />
          ) : detail.error ? (
            <ErrorBox message={detail.error} />
          ) : (
            <>
              {/* تابات الدورة: الاحتساب (إجراءات الحساب والنتائج) · البنود
                  (إجمالي كل بند + بنود الموظفين) · الصرف (الترحيل والصرف
                  والقيود وملخص المبالغ). */}
              <div className="row-actions" style={{ marginBottom: "0.75rem" }}>
                <Button
                  variant={cycleTab === "calc" ? "primary" : "outline-secondary"}
                  size="sm"
                  type="button"
                  onClick={() => setCycleTab("calc")}
                >
                  الاحتساب
                </Button>
                <Button
                  variant={cycleTab === "lines" ? "primary" : "outline-secondary"}
                  size="sm"
                  type="button"
                  onClick={() => setCycleTab("lines")}
                >
                  البنود
                </Button>
                <Button
                  variant={cycleTab === "pay" ? "primary" : "outline-secondary"}
                  size="sm"
                  type="button"
                  onClick={(() => setCycleTab("pay"))}
                >
                  الصرف
                </Button>
              </div>

              {cycleTab === "calc" && (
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
                  </div>
              <ErrorBox message={previewError} />
              {preview && (
                <>
                  <h3 className="card-subtitle">معاينة بدون حفظ</h3>
                  <div className="success-box" role="status">
                    أرقام المعاينة من نفس محرك الاحتساب ولم تُحفظ: لا نتائج ولا اعتماد. اضغط «احتساب» لتثبيتها.
                  </div>
                  <DataTable
                    columns={[
                      { key: "c0", header: "#", width: "2.5rem", render: (row) => previewSerials.get(row.employee) ?? "" },
                      { key: "c1", header: "الموظف", text: true, width: EMPLOYEE_NAME_WIDTH, render: (row) => row.name },
                      { key: "c2", header: "الأساسي", numeric: true, render: (row) => fmtMoney(row.basic_salary) },
                      { key: "c3", header: "الاستحقاقات", numeric: true, render: (row) => fmtMoney(row.earnings) },
                      { key: "c4", header: "الاستقطاعات", numeric: true, render: (row) => fmtMoney(row.deductions) },
                      { key: "c5", header: "الصافي", numeric: true, render: (row) => fmtMoney(row.net_pay) },
                      { key: "c6", header: "تكلفة الشركة", numeric: true, render: (row) => fmtMoney(row.company_cost) },
                    ]}
                    rows={sortedPreviewRows}
                    rowKey={(row) => row.employee}
                    footer={[
                      `الإجمالي (${sortedPreviewRows.length} موظف)`,
                      "",
                      fmtMoney(preview.totals.basic_salary),
                      fmtMoney(preview.totals.earnings),
                      fmtMoney(preview.totals.deductions),
                      fmtMoney(preview.totals.net_pay),
                      fmtMoney(preview.totals.company_cost),
                    ]}
                    tableClassName="table--mobile-cards"
                  />
                </>
              )}

              <h3 className="card-subtitle">نتائج الاحتساب</h3>
              {(cycle.results ?? []).length === 0 ? (
                <p className="muted">لم يُحتسب بعد — اضغط «احتساب» لعرض نتائج الموظفين.</p>
              ) : (
                <DataTable
                  columns={[
                    { key: "c0", header: "#", width: "2.5rem", render: (r) => resultSerials.get(r.id) ?? "" },
                    {
                      key: "c1",
                      header: "الموظف",
                      text: true,
                      width: EMPLOYEE_NAME_WIDTH,
                      render: (r) => (
                        <>
                          {r.employee_name}
                          {r.pack_note ? <div className="muted small">{r.pack_note}</div> : null}
                        </>
                      ),
                    },
                    { key: "c2", header: "الأساسي", numeric: true, render: (r) => fmtMoney(r.basic_salary_snapshot) },
                    { key: "c3", header: "الاستحقاقات", numeric: true, render: (r) => fmtMoney(r.earnings_total) },
                    { key: "c4", header: "الاستقطاعات", numeric: true, render: (r) => fmtMoney(r.employee_deductions_total) },
                    { key: "c5", header: "صافي المستحق", numeric: true, render: (r) => fmtMoney(r.net_pay) },
                    {
                      key: "actions",
                      header: "إجراءات",
                      render: (r) => (
                        <Button variant="outline-secondary" size="sm" type="button"
                          aria-expanded={!!expanded[r.id]}
                          aria-controls={`payroll-detail-${r.id}`}
                          onClick={() => setExpanded((prev) => ({ ...prev, [r.id]: !prev[r.id] }))}
                        >
                          {expanded[r.id] ? "إخفاء التفاصيل" : "التفاصيل"}
                        </Button>
                      ),
                    },
                  ]}
                  rows={sortedResultRows}
                  rowKey={(r) => r.id}
                  renderDetailRow={(r) =>
                    expanded[r.id] ? (
                    <div id={`payroll-detail-${r.id}`}>
                      <div className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
                        <span>حصة صاحب العمل: <strong>{fmtMoney(r.employer_share_total)}</strong></span>
                        <span>تكلفة الشركة: <strong>{fmtMoney(r.company_cost)}</strong></span>
                      </div>
                      {expanded[r.id] && (
                        <div style={{ marginTop: "0.5rem" }}>
                          <DataTable
                            columns={[
                              { key: "c1", header: "العنصر", render: (line) => <>{line.code_snapshot} — {line.name_snapshot}</> },
                              { key: "c2", header: "النوع", render: (line) => KIND_LABELS[line.kind_snapshot] ?? line.kind_snapshot },
                              { key: "c3", header: "المبلغ", numeric: true, render: (line) => fmtMoney(line.amount) },
                              { key: "c4", header: "ملاحظة", render: (line) => (line.display_only ? "عرض فقط" : "—") },
                              {
                                key: "c5",
                                header: "إجراء",
                                render: (line) =>
                                  line.disciplinary &&
                                  cycle &&
                                  !["posted", "paid"].includes(cycle.status) ? (
                                    <Button
                                      variant="outline-secondary"
                                      type="button"
                                      disabled={acting === `line:${line.id}`}
                                      onClick={() => void dismissDisciplinaryLine(line.id)}
                                    >
                                      إلغاء الخصم
                                    </Button>
                                  ) : null,
                              },
                            ]}
                            rows={r.lines ?? []}
                            rowKey={(line) => line.id}
                            tableClassName="table--mobile-cards"
                          />
                          <p className="muted small" style={{ marginTop: "0.35rem" }}>
                            «إلغاء الخصم» بيشيل الجزاء من مرتب الدورة دي بس، والجزاء نفسه بيفضل في سجله.
                          </p>
                        </div>
                      )}
                    </div>
                    ) : null
                  }
                  tableClassName="table--mobile-cards"
                />
              )}
                <div className="form-actions payroll-sticky-actions">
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
                {/* إرجاع لمسودة (قرار ٢٨/١٢): الصرف هو الفيصل لا الترحيل —
                    بلا صرف يرجع ولو القيد مرحّل (يُعكس القيد وتُمسح النتائج). */}
                {canPost && REVERTIBLE.has(cycle.status) && (
                  <Button
                    variant="outline-secondary"
                    type="button"
                    disabled={acting === `${cycle.id}:revert`}
                    title="يرجع الدورة مسودة للتعديل — لو مرحّلة يُعكس قيدها. ممنوع بعد الصرف."
                    onClick={() => {
                      const paid = cycle.status === "paid";
                      const warning = paid
                        ? "الدورة مصروفة من الخزينة — اعكس الصرف الأول قبل الإرجاع لمسودة."
                        : cycle.status === "posted"
                          ? "الدورة مرحّلة: هيتعمل قيد عكسي للترحيل، وتُمسح نتائج الاحتساب، وترجع مسودة. تكمل؟"
                          : "هتُمسح نتائج الاحتساب وترجع الدورة مسودة للتعديل. تكمل؟";
                      if (!window.confirm(warning)) return;
                      void runAction(cycle.id, "revert", () => hrApi.cycles.revertToDraft(cycle.id));
                    }}
                  >
                    {acting === `${cycle.id}:revert` ? "جارٍ الإرجاع…" : "إرجاع لمسودة"}
                  </Button>
                )}
                </div>
                </>
              )}

              {cycleTab === "lines" && (
                <>
                  <ErrorBox message={actionError} />
                  {allLines.length === 0 ? (
                    <p className="muted">لم يُحتسب بعد — اضغط «احتساب» في تاب الاحتساب لعرض البنود.</p>
                  ) : (
                    <>
                      <h3 className="card-subtitle">إجمالي البنود</h3>
                      <DataTable
                        columns={[
                          { key: "c1", header: "البند", text: true, render: (row) => <>{row.code} — {row.name}</> },
                          { key: "c2", header: "النوع", render: (row) => KIND_LABELS[row.kind] ?? row.kind },
                          { key: "c3", header: "عدد الموظفين", numeric: true, render: (row) => row.employees.size },
                          { key: "c4", header: "الإجمالي", numeric: true, render: (row) => fmtMoney(row.amount) },
                        ]}
                        rows={linesSummary}
                        rowKey={(row) => row.key}
                        searchable={false}
                        wrapClassName="table-wrap--search-room"
                        tableClassName="table--mobile-cards"
                      />
                      <h3 className="card-subtitle">بنود الموظفين</h3>
                      <DataTable
                        columns={[
                          {
                            key: "c1",
                            header: "الموظف",
                            text: true,
                            render: (line) => <>{line.employee_code} — {line.employee_name}</>,
                          },
                          { key: "c2", header: "البند", render: (line) => <>{line.code_snapshot} — {line.name_snapshot}</> },
                          { key: "c3", header: "النوع", render: (line) => KIND_LABELS[line.kind_snapshot] ?? line.kind_snapshot },
                          { key: "c4", header: "المبلغ", numeric: true, render: (line) => fmtMoney(line.amount) },
                          { key: "c5", header: "ملاحظة", render: (line) => (line.display_only ? "عرض فقط" : "—") },
                          {
                            key: "c6",
                            header: "إجراء",
                            render: (line) =>
                              line.disciplinary && cycle && !["posted", "paid"].includes(cycle.status) ? (
                                <Button
                                  variant="outline-secondary"
                                  size="sm"
                                  type="button"
                                  disabled={acting === `line:${line.id}`}
                                  onClick={() => void dismissDisciplinaryLine(line.id)}
                                >
                                  إلغاء الخصم
                                </Button>
                              ) : null,
                          },
                        ]}
                        rows={allLines}
                        rowKey={(line) => line.id}
                        wrapClassName="table-wrap--search-room"
                        tableClassName="table--mobile-cards"
                      />
                    </>
                  )}
                </>
              )}

              {cycleTab === "pay" && (
                <>
                  <ErrorBox message={actionError} />
                  <h3 className="card-subtitle">ملخص المبالغ</h3>
                  <DataTable
                    columns={[
                      { key: "c1", header: "الاستحقاقات", numeric: true, render: () => fmtMoney(payTotals.earnings) },
                      { key: "c2", header: "الاستقطاعات", numeric: true, render: () => fmtMoney(payTotals.deductions) },
                      { key: "c3", header: "صافي المستحق", numeric: true, render: () => fmtMoney(payTotals.net) },
                      { key: "c4", header: "حصة صاحب العمل", numeric: true, render: () => fmtMoney(payTotals.employer) },
                      { key: "c5", header: "تكلفة الشركة", numeric: true, render: () => fmtMoney(payTotals.cost) },
                    ]}
                    rows={[{}]}
                    rowKey={() => "totals"}
                    searchable={false}
                    tableClassName="table--mobile-cards"
                  />

                  <div className="form-actions">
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

              {/* قيود الدورة: تظهر بعد الترحيل فقط — قبله مفيش قيود أصلًا
                  (قرار أحمد ٢٧/١٢: اللينك بعد الحفظ/الترحيل، مش زرار دائم). */}
              {(cycle.status === "posted" || cycle.status === "paid") && canViewJournals && (
                <div style={{ marginBottom: "0.6rem" }}>
                  {/* القيد يبان هنا بسطوره (قاعدة ٢٧ ديسمبر) — واللينك للفتح في اليومية. */}
                  <Button
                    variant="outline-secondary"
                    size="sm"
                    type="button"
                    onClick={() => setJournalCycle(journalCycle === cycle.id ? null : cycle.id)}
                  >
                    {journalCycle === cycle.id ? "إخفاء القيد" : "عرض القيد هنا"}
                  </Button>{" "}
                  <Link
                    className="btn btn-sm btn-outline-secondary"
                    to={`/accounting/journals?source_type=payroll&source_id=${cycle.id}`}
                  >
                    قيود اليومية — قيود هذه الدورة
                  </Link>
                </div>
              )}
              {journalCycle === cycle.id && (
                <div style={{ marginBottom: "0.6rem" }}>
                  <JournalEntryCard
                    sourceType="payroll"
                    sourceId={cycle.id}
                    title={`قيود دورة ${fmtDateDMY(cycle.period_start)} — ${fmtDateDMY(cycle.period_end)}`}
                    onClose={() => setJournalCycle(null)}
                  />
                </div>
              )}

              {canPost && cycle.status === "posted" && (
                <form
                  className="form-grid"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!payAccount) return;
                    void runAction(cycle.id, "pay", () =>
                      hrApi.cycles.pay(
                        cycle.id,
                        Number(payAccount),
                        payAmount === "" ? null : Number(payAmount),
                        payDate || null,
                      ),
                    );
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
                  <label className="field">
                    <span>المبلغ (فارغ = المتبقي كله)</span>
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      inputMode="decimal"
                      value={payAmount}
                      onChange={(e) => setPayAmount(e.target.value)}
                      placeholder={payStatus.data?.remaining ?? ""}
                    />
                  </label>
                  <label className="field">
                    <span>تاريخ الصرف</span>
                    <DateInput value={payDate} onChange={(v) => setPayDate(v)} />
                  </label>
                  <div className="form-actions">
                    <Button variant="primary" type="submit" disabled={acting === `${cycle.id}:pay`}>
                      {acting === `${cycle.id}:pay` ? "جارٍ الصرف…" : "صرف"}
                    </Button>
                  </div>
                  {payStatus.data && (
                    <p className="small muted" style={{ gridColumn: "1 / -1", margin: 0 }}>
                      صافي الدورة {fmtMoney(payStatus.data.due)} · اتصرف{" "}
                      {fmtMoney(payStatus.data.paid)} · <strong>المتبقي {fmtMoney(payStatus.data.remaining)}</strong>
                      {payStatus.data.payments.length > 0 && (
                        <>
                          {" — "}
                          {payStatus.data.payments.length} دفعة:{" "}
                          {payStatus.data.payments
                            .map((p) => `${fmtMoney(p.amount)} (${fmtDateDMY(p.payment_date)})`)
                            .join(" · ")}
                        </>
                      )}
                    </p>
                  )}
                </form>
              )}

                </>
              )}
            </>
          )}
        </Card>
      )}      <Card>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
            marginBottom: periodsOpen ? "0.75rem" : 0,
          }}
        >
          <strong>الفترات ({periodRows.length})</strong>
          <Button
            variant="outline-secondary"
            size="sm"
            type="button"
            aria-expanded={periodsOpen}
            aria-controls="payroll-periods"
            onClick={() => setPeriodsOpen((open) => !open)}
          >
            {periodsOpen ? "قفل" : "فتح"}
          </Button>
        </div>
        {periodsOpen && (
          <div id="payroll-periods">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/payroll/new">+ جديد</CreateLink>
        </div>
        <ErrorBox message={actionError} />
          <label className="field" style={{ maxWidth: "14rem", marginBottom: "0.6rem" }}>
            <span>الحالة</span>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">كل الحالات</option>
              {statusOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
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
                    {c.status_display ?? labelOfStatus(STATUS_LABELS, String(c.status ?? "").toLowerCase())}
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
                        عرض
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
            rows={periodRows}
            rowKey={(c) => c.id}
            rowClassName={(c) => selectedId === c.id ? "row-selected" : undefined}
  tableClassName="table--mobile-cards"
/>
        )}
          </div>
        )}
      </Card>


        </>
      )}
    </div>
  );
}
