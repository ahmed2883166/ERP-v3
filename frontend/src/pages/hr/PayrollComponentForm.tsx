// شاشة إضافة/تعديل بند مرتب — مسار مستقل لكل منهما:
// /hr/payroll-components/new و /hr/payroll-components/:id/edit
// بعد الحفظ ترجع للقائمة ومعها رسالة نجاح.
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  hrApi,
  type Account,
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

interface ComponentForm {
  code: string;
  name_ar: string;
  kind: string;
  method: string;
  base: string;
  formula: string;
  default_value: string;
  affects_taxable_base: boolean;
  affects_insurance_base: boolean;
  pay_during_unpaid_leave: boolean;
  is_recurring: boolean;
  is_active: boolean;
  expense_account: string;
  payable_account: string;
}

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
  affects_insurance_base: false,
  pay_during_unpaid_leave: false,
  // HR-12ج: البند اليدوي لا يدخل أجر نهاية الخدمة إلا بعلامة صريحة.
  is_recurring: false,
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
    affects_insurance_base: component.affects_insurance_base === true,
    pay_during_unpaid_leave: component.pay_during_unpaid_leave === true,
    is_recurring: component.is_recurring === true,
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
        affects_insurance_base: form.affects_insurance_base,
        pay_during_unpaid_leave: form.pay_during_unpaid_leave,
        is_recurring: form.is_recurring,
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
      if (editing && initial) await hrApi.payrollComponents.update(initial.id, body);
      else await hrApi.payrollComponents.create(body);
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
          <span>طريقة الحساب *</span>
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
          <span>القيمة الافتراضية</span>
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
          <span>يؤثر في الوعاء الضريبي</span>
          <input
            type="checkbox"
            checked={form.affects_taxable_base}
            disabled={form.kind !== "earning"}
            onChange={(e) => setF("affects_taxable_base", e.target.checked)}
          />
          <small className="muted">
            {form.kind === "earning"
              ? "الاستحقاق يدخل وعاء ضريبة كسب العمل افتراضيًا؛ ألغِ العلامة للبدل المعفى فقط."
              : "لا يخص إلا الاستحقاقات — الاستقطاع وحصة صاحب العمل لا يدخلان وعاء الموظف الضريبي."}
          </small>
        </label>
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
        <label className="field">
          <span>بدل مستمر (يدخل أجر نهاية الخدمة)</span>
          <input
            type="checkbox"
            checked={form.is_recurring}
            onChange={(e) => setF("is_recurring", e.target.checked)}
          />
        </label>
        <label className="field">
          <span>نشط</span>
          <input
            type="checkbox"
            checked={form.is_active}
            onChange={(e) => setF("is_active", e.target.checked)}
          />
        </label>
        {locked && (
          <p className="muted" style={{ gridColumn: "1 / -1" }}>
            بند مرتبط بالنظام ({methodLabel(form.method)}): النوع وطريقة الحساب
            محددان تلقائيًا ولا يتغيران. يمكنك تعديل الاسم والقيمة الافتراضية
            والحسابات والحالة.
          </p>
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
