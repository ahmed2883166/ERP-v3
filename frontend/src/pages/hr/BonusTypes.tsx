// أنواع المكافآت: شاشة تسجيل اسم المكافأة وطريقة احتسابها.
// نوع المكافأة بند مرتبات (استحقاق) — لا كيان مستقل، والحساب على الخادم:
// الشاشة تسجّل النوع فقط، والاحتساب يبقى في محرك المرتبات.
// القائمة في /hr/bonus-types، والإنشاء في /hr/bonus-types/new.
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Account,
  type PayrollComponent,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { AccountPicker } from "../../components/AccountPicker";
import { Button } from "../../components/Button";
import { Card, CreateLink, DataTable, ErrorBox, PageHeader, useLoad } from "../../components/ui";
import { COMPONENT_BASE_LABELS, COMPONENT_METHOD_LABELS } from "./payrollComponentOptions";

/** طرق احتساب المكافأة المتاحة في الشاشة — مطابقة لـPayrollComponent.Method
 *  في الخادم، بلا الطرق القانونية (تأمينات/ضريبة شرائح) لأنها ليست مكافأة. */
const BONUS_METHODS = [
  "fixed",
  "percent_basic",
  "per_day",
  "per_hour",
  "friday_double_day",
  "manual",
  "formula",
];

/** أساس الاحتساب يُستخدم في النسبة والمعادلة فقط. */
const BASE_METHODS = new Set(["percent_basic", "formula"]);

function isBonusType(component: PayrollComponent): boolean {
  return component.kind === "earning" && BONUS_METHODS.includes(component.method);
}

export default function BonusTypesPage() {
  const { user } = useAuth();
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const isNew = Boolean(useMatch("/hr/bonus-types/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create") && hasCompanyPerm("hr:create");

  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const components = useLoad<PayrollComponent[]>(
    () => hrApi.payrollComponents.list(companyId ?? 0),
    [companyId, reloadKey],
  );
  const accounts = useLoad<Account[]>(
    () => apiGet<Account[]>(`/accounting/accounts/?company=${companyId ?? 0}`),
    [companyId],
  );

  // بيانات الفورم
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [method, setMethod] = useState("fixed");
  const [base, setBase] = useState("basic");
  const [defaultValue, setDefaultValue] = useState("0");
  const [taxable, setTaxable] = useState(true); // خاضع للضريبة افتراضيًا
  const [formula, setFormula] = useState("");
  const [expenseAccount, setExpenseAccount] = useState("");

  // حساب المصروف الافتراضي: 6200 (مصروف المرتبات) من دليل الحسابات.
  useEffect(() => {
    if (expenseAccount !== "" || !accounts.data) return;
    const payrollExpense = accounts.data.find((account) => account.code === "6200");
    if (payrollExpense) setExpenseAccount(String(payrollExpense.id));
  }, [accounts.data, expenseAccount]);

  const rows = useMemo(
    () => (components.data ?? []).filter(isBonusType).sort((a, b) => a.code.localeCompare(b.code)),
    [components.data],
  );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    const body: Record<string, unknown> = {
      company: companyId,
      code: code.trim().toUpperCase(),
      name_ar: name.trim(),
      kind: "earning",
      method,
      base,
      default_value: Number(defaultValue || 0),
      affects_taxable_base: taxable,
      affects_insurance_base: false, // المكافأة لا تدخل وعاء التأمين
      pay_during_unpaid_leave: false,
      is_active: true,
    };
    if (method === "formula") body.formula = formula.trim();
    if (expenseAccount !== "") body.expense_account = Number(expenseAccount);
    hrApi.payrollComponents
      .create(body)
      .then(() => {
        setReloadKey((key) => key + 1);
        navigate("/hr/bonus-types", { state: { flash: "تم حفظ نوع المكافأة." } });
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "تعذّر حفظ النوع"))
      .finally(() => setBusy(false));
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "قاعدة حافز/مكافأة جديدة" : "قواعد الحافز والمكافآت"}
        subtitle={
          isNew
            ? "سجّل اسم المكافأة وطريقة احتسابها — الحساب نفسه يتم في الخادم وقت المرتب"
            : "قواعد الحافز والمكافآت المسجلة: الاسم والكود وطريقة الاحتساب والوعاء الضريبي"
        }
      />
      <ErrorBox message={error} />

      {isNew && canCreate && (
        <Card title="بيانات نوع المكافأة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>اسم المكافأة *</span>
              <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={160} />
            </label>
            <label className="field">
              <span>الكود *</span>
              <input
                value={code}
                onChange={(e) => setCode(e.target.value.toUpperCase())}
                required
                maxLength={32}
                dir="ltr"
              />
            </label>
            <label className="field">
              <span>طريقة الاحتساب *</span>
              <select value={method} onChange={(e) => setMethod(e.target.value)} required>
                {BONUS_METHODS.map((key) => (
                  <option key={key} value={key}>
                    {COMPONENT_METHOD_LABELS[key] ?? key}
                  </option>
                ))}
              </select>
            </label>
            {BASE_METHODS.has(method) && (
              <label className="field">
                <span>أساس الاحتساب *</span>
                <select value={base} onChange={(e) => setBase(e.target.value)} required>
                  {Object.entries(COMPONENT_BASE_LABELS).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {method === "formula" && (
              <label className="field">
                <span>المعادلة *</span>
                <input value={formula} onChange={(e) => setFormula(e.target.value)} dir="ltr" required />
              </label>
            )}
            <label className="field">
              <span>القيمة الافتراضية</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={defaultValue}
                onChange={(e) => setDefaultValue(e.target.value)}
              />
            </label>
            <label className="field">
              <span>الوعاء الضريبي *</span>
              <label className="checkbox-row">
                <input type="checkbox" checked={taxable} onChange={(e) => setTaxable(e.target.checked)} />
                <span>خاضع للضريبة (أزل العلامة لو معفاة)</span>
              </label>
            </label>
            <AccountPicker
              accounts={accounts.data ?? []}
              value={expenseAccount}
              onChange={setExpenseAccount}
              label="حساب المصروف (مدين)"
              preferredKind="expense"
              collapsible
              note="يُحمّل عليه مصروف المكافأة عند الترحيل؛ الافتراضي 6200 مصروفات المرتبات والأجور."
            />
            <div className="form-actions">
              <Button type="submit" disabled={busy}>
                حفظ النوع
              </Button>
              <Link className="btn btn-outline-secondary" to="/hr/bonus-types">
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {isNew && !canCreate && (
        <Card>
          <p className="muted">لا تملك صلاحية إضافة نوع مكافأة (hr:create).</p>
        </Card>
      )}

      {!isNew && (
        <Card>
          <div style={{ marginBottom: "0.75rem" }}>
            {canCreate && (
              <CreateLink className="btn btn-primary" to="/hr/bonus-types/new">
                + نوع مكافأة جديد
              </CreateLink>
            )}
          </div>
          <DataTable<PayrollComponent>
            rowKey={(row) => row.id}
            rows={rows}
            emptyMessage="لا توجد أنواع مكافآت بعد — ابدأ بـ«نوع مكافأة جديد»."
            columns={[
              { key: "name_ar", header: "الاسم", text: true },
              { key: "code", header: "الكود" },
              {
                key: "method",
                header: "طريقة الاحتساب",
                render: (row) => COMPONENT_METHOD_LABELS[row.method] ?? row.method,
              },
              {
                key: "base",
                header: "الأساس",
                render: (row) =>
                  BASE_METHODS.has(row.method)
                    ? (COMPONENT_BASE_LABELS[row.base ?? "basic"] ?? "—")
                    : "—",
              },
              {
                key: "default_value",
                header: "القيمة الافتراضية",
                numeric: true,
                render: (row) => fmtMoney(row.default_value ?? 0),
              },
              {
                key: "affects_taxable_base",
                header: "الوعاء الضريبي",
                render: (row) => (row.affects_taxable_base ? "خاضع للضريبة" : "معفى"),
              },
              {
                key: "is_active",
                header: "الحالة",
                render: (row) => (row.is_active === false ? "موقوف" : "نشط"),
              },
            ]}
            tableClassName="table--mobile-cards"
          />
        </Card>
      )}
    </div>
  );
}
