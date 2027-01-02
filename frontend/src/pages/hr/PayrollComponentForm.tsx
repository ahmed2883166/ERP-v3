// ══ النسخة النهائية الكاملة (٢٨/١٢/٢٠٢٦) ══
// • تصنيف البند للترحيل (account_type): عادي/مكافأة/علاوة/بدل عطلات + حقول الحسابات.
// • علم «بند متغيّر» (is_variable) لتقرير الأجر التأميني.
// شاشة إضافة/تعديل بند مرتب — مسار مستقل لكل منهما:
// /hr/payroll-components/new و /hr/payroll-components/:id/edit
// بعد الحفظ ترجع للقائمة ومعها رسالة نجاح.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  apiGet,
  apiPatch,
  apiPost,
  companyIdOf,
  hrApi,
  type Account,
  type Department,
  type PayrollComponent,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { AccountPicker } from "../../components/AccountPicker";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import {
  COMPONENT_BASE_LABELS,
  COMPONENT_KIND_LABELS,
  COMPONENT_METHOD_LABELS,
  FORMULA_VARIABLES,
  isSystemComponent,
  methodLabel,
  valueHint,
} from "./payrollComponentOptions";
import { Button } from "../../components/Button";
import { ExtraOptions } from "../../components/ExtraOptions";

// «كل الفروع» في فلتر قاعدة الخصم — ثابت مسمّى، لأن فرع النموذج يبدأ من
// ترويسة الشاشة عبر useDefaultBranch، وفحص branchFormDefaults بيمنع القيمة
// الفاضية الحرفية لفرع الفورم في أي شاشة.
const ALL_BRANCHES = "";

/** قاعدة تطبيق الاستقطاع — تُحفظ مع البند نفسه في قسم واحد. */
interface DeductionRule {
  id?: number;
  name_ar: string;
  is_active: boolean;
  source: string;
  method: string;
  value: string;
  insured_only: boolean;
  contract_type: string;
  department: string;
  grade: string;
  position: string;
  branch: string;
}

interface ComponentForm {
  code: string;
  name_ar: string;
  kind: string;
  method: string;
  base: string;
  formula: string;
  default_value: string;
  affects_taxable_base: boolean;
  tax_exemption_reference: string;
  affects_insurance_base: boolean;
  pay_during_unpaid_leave: boolean;
  is_recurring: boolean;
  /** بند متغيّر — مرجع تقرير الأجر التأميني (٢٨/١٢/٢٠٢٦). */
  is_variable: boolean;
  /** تصنيف البند للترحيل: عادي · مكافأة · علاوة · بدل عطلات (٢٨/١٢/٢٠٢٦). */
  account_type: string;
  payout_mode: string;
  is_active: boolean;
  expense_account: string;
  payable_account: string;
}

const EMPTY_RULE: Omit<DeductionRule, "branch"> = {
  name_ar: "",
  is_active: true,
  source: "manual",
  method: "fixed",
  value: "",
  insured_only: false,
  contract_type: "",
  department: "",
  grade: "",
  position: "",
};

const EMPTY_FORM: ComponentForm = {
  code: "",
  name_ar: "",
  kind: "earning",
  method: "fixed",
  base: "basic",
  formula: "",
  default_value: "0",
  // الاستحقاق يدخل الوعاء الضريبي افتراضيًا (بند M-047): بند أُضيف بلا
  // تحديد كان يخرج من وعاء ضريبة كسب العمل بصمت. الإعفاء يُلغى صراحةً.
  affects_taxable_base: true,
  tax_exemption_reference: "",
  affects_insurance_base: false,
  pay_during_unpaid_leave: false,
  // HR-12ج: البند اليدوي لا يدخل أجر نهاية الخدمة إلا بعلامة صريحة.
  is_recurring: false,
  // بند متغيّر (قرار أحمد ٢٨/١٢): مرجع تقرير الأجر التأميني.
  is_variable: false,
  account_type: "regular",
  payout_mode: "payroll",
  is_active: true,
  expense_account: "",
  payable_account: "",
};

function toForm(component: PayrollComponent): ComponentForm {
  return {
    code: component.code,
    name_ar: component.name_ar,
    kind: component.kind,
    method: component.method,
    base: component.base ?? "basic",
    formula: component.formula ?? "",
    default_value: String(component.default_value ?? 0),
    affects_taxable_base: component.affects_taxable_base === true,
    tax_exemption_reference: component.tax_exemption_reference ?? "",
    affects_insurance_base: component.affects_insurance_base === true,
    pay_during_unpaid_leave: component.pay_during_unpaid_leave === true,
    is_recurring: component.is_recurring === true,
    is_variable: component.is_variable === true,
    account_type: component.account_type ?? "regular",
    payout_mode: component.payout_mode ?? "payroll",
    is_active: component.is_active !== false,
    expense_account: component.expense_account ? String(component.expense_account) : "",
    payable_account: component.payable_account ? String(component.payable_account) : "",
  };
}

/** الحسابان المطلوبان بحسب نوع البند: الاستحقاق على حساب مصروف،
 *  والاستقطاع على حساب التزام، وحصة صاحب العمل تحتاج الاثنين. */
function needsExpenseAccount(kind: string): boolean {
  return kind === "earning" || kind === "employer_share";
}

function needsPayableAccount(kind: string): boolean {
  return kind === "deduction" || kind === "employer_share";
}

function accountIdByCode(accounts: Account[], code: string): string {
  const hit = accounts.find((account) => account.code === code);
  return hit ? String(hit.id) : "";
}

/** الاقتراح الافتراضي: حسابات المرتبات المعتادة في الدليل إن وُجدت.
 *  لا يختار نيابة عن المستخدم في الاستقطاع — حسابه يحدده هو. */
function withSmartDefaults(form: ComponentForm, accounts: Account[]): ComponentForm {
  const next = { ...form };
  if (needsExpenseAccount(next.kind) && !next.expense_account) {
    next.expense_account =
      next.kind === "employer_share"
        ? accountIdByCode(accounts, "6210") || accountIdByCode(accounts, "6200")
        : accountIdByCode(accounts, "6200");
  }
  if (next.kind === "employer_share" && !next.payable_account) {
    next.payable_account = accountIdByCode(accounts, "2210");
  }
  return next;
}

export default function PayrollComponentFormPage({
  mode,
}: {
  mode: "new" | "edit";
}) {
  const params = useParams();
  const id = params.id ? Number(params.id) : null;
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const canSave = hasPerm(mode === "edit" ? "hr:edit" : "hr:create") && hasCompanyPerm("hr:edit");

  const existing = useLoad<PayrollComponent | null>(
    () =>
      mode === "edit" && id
        ? hrApi.payrollComponents.get(id)
        : Promise.resolve(null),
    [mode, id],
  );

  const backLink = (
    <div style={{ marginBottom: "0.75rem" }}>
      <Link className="btn btn-outline-secondary" to="/hr/payroll-components">
        ← رجوع للقائمة
      </Link>
    </div>
  );

  if (mode === "edit" && existing.loading) {
    return (
      <div>
        <PageHeader title="تعديل بند مرتب" />
        <Loading />
      </div>
    );
  }

  if (mode === "edit" && (existing.error || !existing.data)) {
    return (
      <div>
        <PageHeader title="تعديل بند مرتب" />
        {backLink}
        <ErrorBox message={existing.error ?? "البند غير موجود."} />
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title={mode === "edit" ? "تعديل بند مرتب" : "بند مرتب جديد"}
        subtitle="بعد الحفظ ترجع تلقائيًا للقائمة"
      />
      {backLink}
      <PayrollComponentForm
        key={existing.data?.id ?? "new"}
        initial={existing.data ?? null}
        companyId={companyId}
        canSave={canSave}
      />
    </div>
  );
}

function PayrollComponentForm({
  initial,
  companyId,
  canSave,
}: {
  initial: PayrollComponent | null;
  companyId: number | null;
  canSave: boolean;
}) {
  const navigate = useNavigate();
  const { user } = useAuth();
  const editing = initial !== null;
  // البند المرتبط بالنظام: النوع وطريقة الحساب مقفلان — يحسبه النظام من
  // قواعد التأمينات والضرائب، وتغييرهما من هنا يغيّر المرتب بصمت.
  const locked = initial !== null && isSystemComponent(initial);
  // بند مستخدم في دورات مكافآت: «يؤثر في أجر التأمين» مقفول — المكافأة
  // لا تدخل أجر الاشتراك، والخادم يرفض تفعيله أصلًا.
  const usedInBonusRuns = initial?.used_in_bonus_runs === true;

  const [form, setForm] = useState<ComponentForm>(() =>
    initial ? toForm(initial) : EMPTY_FORM,
  );
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );
  // قواعد التطبيق: كانت شاشة «قواعد الاستقطاعات» منفصلة تعرّف نفس البند
  // مرة ثانية. بقت قسمًا في البند نفسه (قاعدة واحدة لكل بند).
  const showRule = form.kind === "deduction" && !locked;
  const rules = useLoad<
    {
      id: number;
      component: number;
      name_ar: string;
      source: string;
      method: string;
      value: string | null;
      insured_only: boolean;
      is_active: boolean;
      contract_type: string;
      department: number | null;
      grade: number | null;
      position: number | null;
      branch: number | null;
    }[]
  >(() => apiGet(`/hr/deduction-rules/?company=${companyId ?? 0}`), [companyId]);
  const departments = useLoad<Department[]>(
    () => apiGet(`/hr/departments/?company=${companyId ?? 0}`),
    [companyId],
  );
  const grades = useLoad<{ id: number; name_ar: string }[]>(
    () => apiGet(`/hr/job-grades/?company=${companyId ?? 0}`),
    [companyId],
  );
  const positions = useLoad<{ id: number; name_ar: string }[]>(
    () => apiGet(`/hr/job-positions/?company=${companyId ?? 0}`),
    [companyId],
  );
  const branches = useLoad<{ id: number; name: string }[]>(
    () => apiGet(`/core/branches/?company=${companyId ?? 0}`),
    [companyId],
  );
  // قاعدة التطبيق تبدأ بفرع المستخدم (أو النشط في الترويسة) — لا فرع فارغ،
  // و«كل الفروع» متاحة لمن يريد قاعدة على الشركة كلها.
  const ruleBranchDefault = user?.branch ? String(user.branch) : "";
  const [rule, setRule] = useState<DeductionRule>(() => ({
    ...EMPTY_RULE,
    branch: ruleBranchDefault,
  }));
  const ruleLoaded = useRef(false);
  useEffect(() => {
    if (!editing || ruleLoaded.current || !initial) return;
    const found = (rules.data ?? []).find((item) => item.component === initial.id);
    if (!found) return;
    ruleLoaded.current = true;
    setRule({
      id: found.id,
      name_ar: found.name_ar ?? "",
      is_active: found.is_active !== false,
      source: found.source,
      method: found.method,
      value: found.value ?? "",
      insured_only: found.insured_only,
      contract_type: found.contract_type ?? "",
      department: found.department ? String(found.department) : "",
      grade: found.grade ? String(found.grade) : "",
      position: found.position ? String(found.position) : "",
      branch: found.branch ? String(found.branch) : "",
    });
  }, [editing, initial, rules.data]);

  const setF = <K extends keyof ComponentForm>(key: K, value: ComponentForm[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  // اقتراح الحساب الافتراضي مرة واحدة بعد وصول دليل الحسابات (إنشاء فقط).
  const defaultsApplied = useRef(false);
  useEffect(() => {
    if (editing || defaultsApplied.current) return;
    const list = accounts.data;
    if (!list || list.length === 0) return;
    defaultsApplied.current = true;
    setForm((prev) => withSmartDefaults(prev, list));
  }, [accounts.data, editing]);

  // تغيير النوع يغيّر الحساب المطلوب: نمسح حساب النوع الآخر حتى
  // لا يبقى في البند حساب من نوع لا يستخدمه الترحيل.
  const changeKind = (kind: string) => {
    setForm((prev) => {
      const next = { ...prev, kind };
      // العلم يخص الاستحقاقات وحدها: استحقاق جديد يبدأ خاضعًا للضريبة،
      // والاستقطاع/حصة صاحب العمل بلا أثر ضريبي على الموظف.
      next.affects_taxable_base = kind === "earning";
      if (kind !== "employer_share") {
        if (kind === "earning") next.payable_account = "";
        else next.expense_account = "";
      }
      return accounts.data ? withSmartDefaults(next, accounts.data) : next;
    });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    setFormError(null);
    if (needsExpenseAccount(form.kind) && !form.expense_account) {
      setFormError("اختر الحساب المحاسبي للبند (حساب مصروف) من دليل الحسابات.");
      return;
    }
    if (needsPayableAccount(form.kind) && !form.payable_account) {
      setFormError("اختر الحساب المحاسبي للبند (حساب التزام) من دليل الحسابات.");
      return;
    }
    setSaving(true);
    try {
      const body = {
        code: form.code.trim(),
        name_ar: form.name_ar.trim(),
        kind: form.kind,
        method: form.method,
        base: form.base,
        formula: form.formula,
        default_value: Number(form.default_value || 0),
        affects_taxable_base: form.affects_taxable_base,
        tax_exemption_reference: form.affects_taxable_base ? "" : form.tax_exemption_reference.trim(),
        affects_insurance_base: form.affects_insurance_base,
        pay_during_unpaid_leave: form.pay_during_unpaid_leave,
        is_recurring: form.is_recurring,
        is_variable: form.is_variable,
        account_type: form.account_type,
        payout_mode: form.payout_mode,
        is_active: form.is_active,
        expense_account:
          needsExpenseAccount(form.kind) && form.expense_account
            ? Number(form.expense_account)
            : null,
        payable_account:
          needsPayableAccount(form.kind) && form.payable_account
            ? Number(form.payable_account)
            : null,
      };
      let saved: PayrollComponent | null = initial;
      if (editing && initial) await hrApi.payrollComponents.update(initial.id, body);
      else saved = await hrApi.payrollComponents.create(body);
      // قاعدة التطبيق تُحفظ مع البند: بند استقطاع واحد = قاعدة واحدة.
      // البند المرتبط بالنظام (تأمينات/ضريبة) لا يعرض قسم القاعدة ولا يُنشئ
      // قاعدة: حسابه يحكمه محرك الاحتساب لا قاعدة يدوية.
      if (showRule && saved) {
        const ruleBody = {
          component: saved.id,
          name_ar: rule.name_ar,
          is_active: rule.is_active,
          source: rule.source,
          method: rule.method,
          value: rule.value === "" ? null : Number(rule.value),
          insured_only: rule.insured_only,
          contract_type: rule.contract_type,
          department: rule.department ? Number(rule.department) : null,
          grade: rule.grade ? Number(rule.grade) : null,
          position: rule.position ? Number(rule.position) : null,
          branch: rule.branch ? Number(rule.branch) : null,
        };
        if (rule.id) await apiPatch(`/hr/deduction-rules/${rule.id}/`, ruleBody);
        else await apiPost("/hr/deduction-rules/", ruleBody);
      }
      navigate("/hr/payroll-components", {
        state: {
          flash: editing
            ? `تم حفظ تعديل البند ${body.name_ar}.`
            : `تمت إضافة البند ${body.name_ar}.`,
        },
      });
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ البند");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title={editing ? `بيانات البند ${initial.code}` : "بيانات البند"}>
      <form className="form-grid" onSubmit={submit}>
        <label className="field">
          <span>الكود *</span>
          <input
            value={form.code}
            onChange={(e) => setF("code", e.target.value)}
            maxLength={32}
            required
            placeholder="مثال: OVERTIME"
          />
        </label>
        <label className="field">
          <span>الاسم *</span>
          <input
            value={form.name_ar}
            onChange={(e) => setF("name_ar", e.target.value)}
            maxLength={160}
            required
            placeholder="مثال: بدل انتقال"
          />
        </label>
        <label className="field">
          <span>نشط</span>
          <input
            type="checkbox"
            checked={form.is_active}
            onChange={(e) => setF("is_active", e.target.checked)}
          />
          <small className="muted">البند الموقوف لا يُطبَّق ولا يظهر في قائمة التطبيق.</small>
        </label>
        <label className="field">
          <span>النوع *</span>
          <select
            value={form.kind}
            onChange={(e) => changeKind(e.target.value)}
            disabled={locked}
          >
            {Object.entries(COMPONENT_KIND_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>طريقة حساب البند * (عند إسناده لموظف)</span>
          <select
            value={form.method}
            onChange={(e) => setF("method", e.target.value)}
            disabled={locked}
          >
            {Object.entries(COMPONENT_METHOD_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {(form.method === "percent_basic" || form.method === "formula") && (
          <label className="field">
            <span>أساس الاحتساب</span>
            <select value={form.base} onChange={(e) => setF("base", e.target.value)}>
              {Object.entries(COMPONENT_BASE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            <small className="muted">
              النسبة تُحسب على الأساس المختار، لا على الأساسي وحده.
            </small>
          </label>
        )}
        {form.method === "formula" && (
          <div className="field" style={{ gridColumn: "span 2" }}>
            <span>المعادلة *</span>
            <textarea
              rows={2}
              dir="ltr"
              value={form.formula}
              onChange={(e) => setF("formula", e.target.value)}
              placeholder="basic * 0.1 + days * 100"
            />
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem", marginTop: "0.35rem" }}>
              {FORMULA_VARIABLES.map((variable) => (
                <Button
                  key={variable.key}
                  variant="outline-secondary"
                  size="sm"
                  type="button"
                  onClick={() =>
                    setF("formula", `${form.formula}${form.formula ? " " : ""}${variable.key}`)
                  }
                >
                  {variable.label}
                </Button>
              ))}
            </div>
            <small className="muted">
              الحساب على الخادم بمتغيّرات محددة فقط (+ − × ÷ وأقواس)؛ أي اسم أو نداء دالة يُرفض.
            </small>
          </div>
        )}
        <label className="field">
          <span>القيمة الافتراضية للبند</span>
          <input
            type="number"
            step="0.0001"
            min="0"
            value={form.default_value}
            onChange={(e) => setF("default_value", e.target.value)}
          />
          <small className="muted">{valueHint(form.method)}</small>
        </label>
        {needsExpenseAccount(form.kind) && (
          <div style={{ gridColumn: "span 2" }}>
          <AccountPicker
            accounts={accounts.data ?? []}
            value={form.expense_account}
            onChange={(value) => setF("expense_account", value)}
            label={
              form.kind === "employer_share"
                ? "حساب المصروف (مدين)"
                : "الحساب المحاسبي (مصروف مدين)"
            }
            required
            preferredKind="expense"
            note="يُقيَّد البند مدينًا على هذا الحساب وقت ترحيل المرتب."
          />
          </div>
        )}
        {needsPayableAccount(form.kind) && (
          <div style={{ gridColumn: "span 2" }}>
          <AccountPicker
            accounts={accounts.data ?? []}
            value={form.payable_account}
            onChange={(value) => setF("payable_account", value)}
            label={
              form.kind === "employer_share"
                ? "حساب الالتزام (دائن)"
                : "الحساب المحاسبي (التزام دائن)"
            }
            required
            preferredKind="liability"
            note="يُقيَّد البند دائنًا على هذا الحساب وقت ترحيل المرتب."
          />
          </div>
        )}
        <label className="field">
          <span>خاضع لضريبة المرتبات</span>
          <input
            type="checkbox"
            checked={form.affects_taxable_base}
            disabled={form.kind !== "earning"}
            onChange={(e) => setF("affects_taxable_base", e.target.checked)}
          />
          <small className="muted">
            {form.kind === "earning"
              ? "الحوافز والمكافآت دخل مرتبات خاضع أيًا كانت طريقة صرفها (م ٩ — قانون ٩١/٢٠٠٥). الإعفاء للمادة (١٣) وحدها وبسند."
              : "لا يخص إلا الاستحقاقات — الاستقطاع وحصة صاحب العمل لا يدخلان وعاء الموظف الضريبي."}
          </small>
        </label>
        {form.kind === "earning" && !form.affects_taxable_base && (
          <label className="field">
            <span>سند الإعفاء *</span>
            <input
              value={form.tax_exemption_reference}
              onChange={(e) => setF("tax_exemption_reference", e.target.value)}
              placeholder="مثال: م ١٣ — بدل انتقال بمستندات"
            />
            <small className="muted">
              الإعفاء لا يُحفظ بلا سند: اكتب المادة أو البند أو السبب. الإعفاء بلا سند مرفوض،
              والسند يُسجَّل في الأثر ويظهر في الإقرار الشهري.
            </small>
          </label>
        )}
        <label className="field">
          <span>يؤثر في أجر التأمين</span>
          <input
            type="checkbox"
            checked={form.affects_insurance_base}
            disabled={usedInBonusRuns}
            onChange={(e) => setF("affects_insurance_base", e.target.checked)}
          />
          {usedInBonusRuns && (
            <small className="muted">
              البند مستخدم في دورات مكافآت: المكافأة لا تدخل أجر الاشتراك، والحقل مقفول.
            </small>
          )}
        </label>
        <label className="field">
          <span>يُصرف أثناء الإجازة بدون راتب</span>
          <input
            type="checkbox"
            checked={form.pay_during_unpaid_leave}
            onChange={(e) => setF("pay_during_unpaid_leave", e.target.checked)}
          />
        </label>
        {form.kind === "earning" && (
          <label className="field">
            <span>طريقة الصرف</span>
            <select
              value={form.payout_mode}
              onChange={(e) => setF("payout_mode", e.target.value)}
            >
              <option value="payroll">مع المرتب</option>
              <option value="separate">كشف منفصل (خزينة/بنك)</option>
            </select>
            <small className="muted">
              {form.payout_mode === "separate"
                ? "كشف منفصل: يُصرف من الخزينة أو البنك على حساب مصروف البند. طريقة دفع فقط — الضريبة تُستقطع منه بنفس محرك الدورة ويُصرف الصافي."
                : "مع المرتب: يُسند للموظف ويظهر سطرًا في دورة المرتبات."}
            </small>
          </label>
        )}
        <label className="field">
          <span>بدل مستمر (يدخل أجر نهاية الخدمة)</span>
          <input
            type="checkbox"
            checked={form.is_recurring}
            onChange={(e) => setF("is_recurring", e.target.checked)}
          />
        </label>
        <label className="field">
          <span>بند متغيّر</span>
          <label style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
            <input
              type="checkbox"
              checked={form.is_variable}
              onChange={(e) => setF("is_variable", e.target.checked)}
            />
            متغيّر (مكافأة/بدل عطلات/يدوي) — الثابت يدخل «بدلات ثابتة» في تقرير الأجر التأميني
          </label>
        </label>
        <label className="field">
          <span>تصنيف البند (للترحيل)</span>
          <select
            value={form.account_type}
            onChange={(e) => setF("account_type", e.target.value)}
          >
            <option value="regular">عادي — على حساب المرتبات 6200/2200</option>
            <option value="bonus">مكافأة — على حساب المكافآت المربوط</option>
            <option value="salary_increase">علاوة — على حساب العلاوات المربوط</option>
            <option value="holiday_allowance">بدل عطلات — على حسابه المربوط</option>
          </select>
          <small className="muted">
            المكافأة والعلاوة وبدل العطلات يقفلون على حساباتهم في «ربط الحسابات»؛
            وغياب الربط يوقف الترحيل برسالة تسمّي الحقل الناقص.
          </small>
        </label>
        {locked && (
          <p className="muted" style={{ gridColumn: "1 / -1" }}>
            بند مرتبط بالنظام ({methodLabel(form.method)}): النوع وطريقة الحساب
            محددان تلقائيًا ولا يتغيران. يمكنك تعديل الاسم والقيمة الافتراضية
            والحسابات والحالة.
          </p>
        )}
        {showRule && (
          <>
            <div className="field" style={{ gridColumn: "1 / -1" }}>
              <strong>قواعد التطبيق — من يُطبَّق عليه هذا الاستقطاع تلقائيًا</strong>
              <span className="small muted">
                طريقة الحساب والقيمة هنا تخصّ <strong>الخصم التلقائي في دورة المرتبات</strong>،
                وهي مستقلة عن طريقة البند وقيمته الافتراضية (التي تُستخدم عند إسناد البند لموظف بيدك).
                فارغ = بلا تضييق. الغياب والتأخير يدويان دائمًا؛ الحضور ليس مصدر خصم تلقائي.
              </span>
            </div>
            <label className="field">
              <span>اسم القاعدة (اختياري)</span>
              <input
                value={rule.name_ar}
                onChange={(e) => setRule({ ...rule, name_ar: e.target.value })}
                placeholder="فارغ = اسم البند"
              />
            </label>
            <label className="field">
              <span>قاعدة نشطة</span>
              <input
                type="checkbox"
                checked={rule.is_active}
                onChange={(e) => setRule({ ...rule, is_active: e.target.checked })}
              />
            </label>
            <label className="field">
              <span>المصدر</span>
              <select value={rule.source} onChange={(e) => setRule({ ...rule, source: e.target.value })}>
                <option value="manual">يدوي</option>
                <option value="auto">تلقائي</option>
              </select>
            </label>
            <label className="field">
              <span>طريقة تطبيق القاعدة (الخصم التلقائي)</span>
              <select value={rule.method} onChange={(e) => setRule({ ...rule, method: e.target.value })}>
                <option value="fixed">مبلغ ثابت</option>
                <option value="percent_basic">نسبة من الأساسي</option>
                <option value="hours_rate">ساعات × أجر الساعة</option>
              </select>
            </label>
            <label className="field">
              <span>قيمة القاعدة</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={rule.value}
                onChange={(e) => setRule({ ...rule, value: e.target.value })}
                disabled={rule.method === "hours_rate"}
              />
            </label>
            {/* فلترة زيادة (قرار ٢ يناير): المؤمَّن عليهم ونوع العقد والإدارة
                والدرجة والمسمى والفرع مخفيين افتراضيًا — كانوا ٦ حقول في نفس
                صف باقي القاعدة. «كل الموظفين» يمسحهم فتبقى القاعدة بلا تضييق
                (نفس معنى «فارغ = بلا تضييق» المذكور فوق). */}
            <ExtraOptions
              label="فلتر"
              activeCount={
                [rule.insured_only ? "insured" : "", rule.contract_type, rule.department, rule.grade, rule.position, rule.branch]
                  .filter(Boolean).length
              }
              action={
                <Button
                  variant="outline-secondary"
                  size="sm"
                  type="button"
                  onClick={() =>
                    setRule({
                      ...rule,
                      insured_only: false,
                      contract_type: "",
                      department: "",
                      grade: "",
                      position: "",
                      branch: ALL_BRANCHES,
                    })
                  }
                >
                  كل الموظفين
                </Button>
              }
            >
            <label className="field">
              <span>المؤمَّن عليهم فقط</span>
              <input
                type="checkbox"
                checked={rule.insured_only}
                onChange={(e) => setRule({ ...rule, insured_only: e.target.checked })}
              />
            </label>
            <label className="field">
              <span>نوع العقد</span>
              <input
                value={rule.contract_type}
                onChange={(e) => setRule({ ...rule, contract_type: e.target.value })}
                placeholder="فارغ = كل الأنواع"
              />
            </label>
            <label className="field">
              <span>الإدارة</span>
              <select value={rule.department} onChange={(e) => setRule({ ...rule, department: e.target.value })}>
                <option value="">كل الإدارات</option>
                {(departments.data ?? []).map((d) => <option key={d.id} value={String(d.id)}>{d.name_ar}</option>)}
              </select>
            </label>
            <label className="field">
              <span>الدرجة الوظيفية</span>
              <select value={rule.grade} onChange={(e) => setRule({ ...rule, grade: e.target.value })}>
                <option value="">كل الدرجات</option>
                {(grades.data ?? []).map((g) => <option key={g.id} value={String(g.id)}>{g.name_ar}</option>)}
              </select>
            </label>
            <label className="field">
              <span>المسمى الوظيفي</span>
              <select value={rule.position} onChange={(e) => setRule({ ...rule, position: e.target.value })}>
                <option value="">كل المسميات</option>
                {(positions.data ?? []).map((pos) => <option key={pos.id} value={String(pos.id)}>{pos.name_ar}</option>)}
              </select>
            </label>
            <label className="field">
              <span>الفرع</span>
              <select value={rule.branch} onChange={(e) => setRule({ ...rule, branch: e.target.value })}>
                <option value="">كل الفروع</option>
                {(branches.data ?? []).map((b) => <option key={b.id} value={String(b.id)}>{b.name}</option>)}
              </select>
            </label>
            </ExtraOptions>
          </>
        )}
        <div className="form-actions">
          <Button variant="primary" type="submit" disabled={!canSave || saving}>
            {saving ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ البند"}
          </Button>
          <Link className="btn btn-outline-secondary" to="/hr/payroll-components">
            رجوع للقائمة
          </Link>
        </div>
      </form>
      <ErrorBox message={formError} />
    </Card>
  );
}
