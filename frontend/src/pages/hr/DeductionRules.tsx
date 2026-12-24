// قواعد الاستقطاعات: تعريف نوع الاستقطاع فوق بند مرتب من نوع «استقطاع».
// البند نفسه يُعرَّف في شاشة بنود المرتب؛ هنا نحدد كيف يُحتسب ولمن يُطبَّق
// ومن مصدره (تلقائي/يدوي). التلقائي الإجباري ثلاثة فقط: تأمينات حصة العامل،
// الضريبة، قسط السلفة — ولا تُدخل لها قيمة. الغياب والتأخير يدويان دائمًا:
// الحضور ليس مصدر خصم تلقائي (قرار أحمد، ٢٤ ديسمبر ٢٠٢٦).
import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate, useSearchParams } from "react-router-dom";
import { apiDelete, apiGet, apiPatch, apiPost, companyIdOf, type Department, type PayrollComponent } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Button } from "../../components/Button";
import { Card, CreateLink, DataTable, ErrorBox, PageHeader, useLoad } from "../../components/ui";
import { labelOfStatus } from "../../labels";

interface DeductionRule {
  id: number;
  component: number;
  component_code?: string;
  component_name?: string;
  name_ar: string;
  source: string;
  method: string;
  value?: string | null;
  is_system: boolean;
  insured_only: boolean;
  contract_type?: string;
  department?: number | null;
  is_active: boolean;
}

const SOURCE_LABELS: Record<string, string> = { auto: "تلقائي", manual: "يدوي" };
const METHOD_LABELS: Record<string, string> = {
  fixed: "مبلغ ثابت",
  percent_basic: "نسبة من الأساسي",
  hours_rate: "ساعات × أجر الساعة",
  loan_installment: "قسط من جدول السلف",
  system: "محسوب تلقائيًا من القواعد",
};

/** الطرق التي تأخذ قيمة يدوية، ونوع القيمة المعروض. */
const VALUE_METHODS: Record<string, { label: string; unit: string }> = {
  fixed: { label: "المبلغ", unit: "جنيه" },
  percent_basic: { label: "النسبة", unit: "%" },
};

export default function DeductionRulesPage() {
  const { user } = useAuth();
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const isNew = Boolean(useMatch("/hr/deduction-rules/new"));
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const editingId = params.get("rule");
  const canCreate = hasPerm("hr:create") && hasCompanyPerm("hr:create");
  const canEdit = hasPerm("hr:edit");
  const canDelete = hasPerm("hr:delete");

  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const rules = useLoad<DeductionRule[]>(
    () => apiGet(`/hr/deduction-rules/?company=${companyId ?? 0}`),
    [companyId, reloadKey],
  );
  const components = useLoad<PayrollComponent[]>(
    () => apiGet(`/hr/payroll-components/?company=${companyId ?? 0}`),
    [companyId],
  );
  const departments = useLoad<Department[]>(
    () => apiGet(`/hr/departments/?company=${companyId ?? 0}`),
    [companyId],
  );

  const [component, setComponent] = useState("");
  const [nameAr, setNameAr] = useState("");
  const [source, setSource] = useState("manual");
  const [method, setMethod] = useState("fixed");
  const [value, setValue] = useState("");
  const [insuredOnly, setInsuredOnly] = useState(false);
  const [contractType, setContractType] = useState("");
  const [department, setDepartment] = useState("");

  // تعديل قاعدة قائمة: تُملأ الحقول من السجل.
  useEffect(() => {
    if (!editingId) return;
    apiGet<DeductionRule>(`/hr/deduction-rules/${editingId}/`)
      .then((rule) => {
        setComponent(String(rule.component));
        setNameAr(rule.name_ar ?? "");
        setSource(rule.source);
        setMethod(rule.method);
        setValue(rule.value ? String(Number(rule.value)) : "");
        setInsuredOnly(Boolean(rule.insured_only));
        setContractType(rule.contract_type ?? "");
        setDepartment(rule.department ? String(rule.department) : "");
      })
      .catch((err) => setError(err instanceof Error ? err.message : "تعذّر تحميل القاعدة"));
  }, [editingId]);

  const deductionComponents = (components.data ?? []).filter((c) => c.kind === "deduction");
  const valueMethod = VALUE_METHODS[method];

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    const body = {
      component: Number(component),
      name_ar: nameAr,
      source,
      method,
      value: valueMethod ? Number(value) : null,
      insured_only: insuredOnly,
      contract_type: contractType,
      department: department ? Number(department) : null,
    };
    const request = editingId
      ? apiPatch(`/hr/deduction-rules/${editingId}/`, body)
      : apiPost("/hr/deduction-rules/", body);
    request
      .then(() => {
        setReloadKey((k) => k + 1);
        navigate("/hr/deduction-rules");
      })
      .catch((err) => setError(err instanceof Error ? err.message : "تعذّر حفظ القاعدة"))
      .finally(() => setBusy(false));
  };

  const toggleActive = (rule: DeductionRule) => {
    setError(null);
    apiPatch(`/hr/deduction-rules/${rule.id}/`, { is_active: !rule.is_active })
      .then(() => setReloadKey((k) => k + 1))
      .catch((err) => setError(err instanceof Error ? err.message : "تعذّر تغيير حالة القاعدة"));
  };

  const removeRule = (rule: DeductionRule) => {
    setError(null);
    apiDelete(`/hr/deduction-rules/${rule.id}/`)
      .then(() => setReloadKey((k) => k + 1))
      .catch((err) => setError(err instanceof Error ? err.message : "تعذّر حذف القاعدة"));
  };

  return (
    <>
      <PageHeader
        title={isNew ? (editingId ? "تعديل قاعدة استقطاع" : "قاعدة استقطاع جديدة") : "قواعد الاستقطاعات"}
        subtitle={
          isNew
            ? "القاعدة تحدد كيف يُحتسب الاستقطاع ولمن يُطبَّق — البند نفسه يُعرَّف في «بنود المرتب»"
            : "تعريف أنواع الاستقطاع فوق بنود المرتب. تلقائي إجباري: تأمينات العامل · الضريبة · قسط السلفة. الغياب والتأخير يدويان دائمًا"
        }
      />
      <ErrorBox message={error} />
      {isNew ? (
        <Card title="بيانات القاعدة">
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>بند الاستقطاع *</span>
              <select value={component} onChange={(e) => setComponent(e.target.value)} required disabled={Boolean(editingId)}>
                <option value="">— اختر بندًا من نوع استقطاع —</option>
                {deductionComponents.map((c) => (
                  <option key={c.id} value={String(c.id)}>{c.code} — {c.name_ar}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>الاسم في القواعد</span>
              <input value={nameAr} onChange={(e) => setNameAr(e.target.value)} placeholder="مثال: خصم غياب" />
            </label>
            <label className="field">
              <span>المصدر *</span>
              <select value={source} onChange={(e) => setSource(e.target.value)}>
                <option value="manual">يدوي</option>
                <option value="auto">تلقائي</option>
              </select>
            </label>
            <label className="field">
              <span>طريقة الحساب *</span>
              <select
                value={method}
                onChange={(e) => {
                  setMethod(e.target.value);
                  if (!VALUE_METHODS[e.target.value]) setValue("");
                }}
              >
                {Object.entries(METHOD_LABELS).map(([v, label]) => (
                  <option key={v} value={v}>{label}</option>
                ))}
              </select>
            </label>
            {valueMethod ? (
              <label className="field">
                <span>{valueMethod.label} ({valueMethod.unit}) *</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  required
                  placeholder={method === "percent_basic" ? "مثال: 10" : "مثال: 300"}
                />
              </label>
            ) : (
              <div className="field">
                <span>القيمة</span>
                <div className="muted small">
                  {method === "hours_rate"
                    ? "بتيجي من الحضور (ساعات × أجر الساعة) — مفيش قيمة يدوية هنا"
                    : method === "loan_installment"
                      ? "بتتولد من جدول أقساط السلفة — مفيش قيمة يدوية هنا"
                      : "بيتولد من النظام — مفيش قيمة يدوية هنا"}
                </div>
              </div>
            )}
            <label className="field">
              <span>نوع العقد</span>
              <select value={contractType} onChange={(e) => setContractType(e.target.value)}>
                <option value="">كل الأنواع</option>
                <option value="permanent">دائم</option>
                <option value="fixed">محدد المدة</option>
                <option value="temporary">مؤقت</option>
              </select>
            </label>
            <label className="field">
              <span>الإدارة</span>
              <select value={department} onChange={(e) => setDepartment(e.target.value)}>
                <option value="">كل الإدارات</option>
                {(departments.data ?? []).map((d) => (
                  <option key={d.id} value={String(d.id)}>{d.name_ar}</option>
                ))}
              </select>
            </label>
            <div className="field">
              <span>الاستحقاق</span>
              <label
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.5rem",
                  height: "100%",
                  minHeight: "2.4rem",
                }}
              >
                <input type="checkbox" checked={insuredOnly} onChange={(e) => setInsuredOnly(e.target.checked)} />
                <span>للمؤمَّن عليهم فقط</span>
              </label>
            </div>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={busy}>حفظ القاعدة</button>
              <Link className="btn btn-outline-secondary" to="/hr/deduction-rules">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      ) : (
        <Card title="قواعد الاستقطاع">
          {canCreate && (
            <div className="form-actions" style={{ marginBottom: "0.75rem" }}>
              <CreateLink to="/hr/deduction-rules/new">قاعدة جديدة</CreateLink>
            </div>
          )}
          <DataTable
            rows={rules.data ?? []}
            rowKey={(row) => row.id}
            empty="لا توجد قواعد استقطاع بعد"
            columns={[
              { key: "name", header: "القاعدة", render: (row) => row.name_ar || row.component_name || row.component_code || "—" },
              { key: "source", header: "المصدر", render: (row) => labelOfStatus(SOURCE_LABELS, row.source) },
              { key: "method", header: "طريقة الحساب", render: (row) => METHOD_LABELS[row.method] ?? row.method },
              {
                key: "value",
                header: "القيمة",
                numeric: true,
                render: (row) =>
                  row.value
                    ? row.method === "percent_basic"
                      ? `${Number(row.value)}%`
                      : Number(row.value).toLocaleString("en-US")
                    : "—",
              },
              { key: "insured", header: "المؤمَّنون فقط", render: (row) => (row.insured_only ? "نعم" : "—") },
              { key: "active", header: "الحالة", render: (row) => (row.is_active ? "نشطة" : "موقوفة") },
              {
                key: "actions",
                header: "إجراءات",
                render: (row) => (
                  <span style={{ display: "inline-flex", gap: "0.35rem" }}>
                    {canEdit && (
                      <Link className="btn btn-sm btn-outline-secondary" to={`/hr/deduction-rules/new?rule=${row.id}`}>
                        تعديل
                      </Link>
                    )}
                    {canEdit && (
                      <Button
                        variant="outline-secondary"
                        type="button"
                        disabled={row.is_system}
                        title={row.is_system ? "القاعدة النظامية تُحسب دائمًا ولا تُوقف" : undefined}
                        onClick={() => toggleActive(row)}
                      >
                        {row.is_active ? "إيقاف" : "تشغيل"}
                      </Button>
                    )}
                    {canDelete && !row.is_system && (
                      <Button variant="outline-secondary" type="button" onClick={() => removeRule(row)}>
                        حذف
                      </Button>
                    )}
                  </span>
                ),
              },
            ]}
          />
        </Card>
      )}
    </>
  );
}
