// التأمينات الاجتماعية: حدود الأجر التأميني والنسب كفترات سريان مؤرخة.
// كل فترة هي نفس مصدر المحرك (قواعد المرتبات)، والاحتساب يقرأ الفترة
// الواقعة فيها نهاية فترة الدورة لا آخر قيم — فدورة قديمة تبقى بنسبها.
import { useEffect, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  apiGet,
  companyIdOf,
  fmtMoney,
  hrApi,
  type Employee,
  type InsurancePeriod,
  type InsurancePreview,
  type InsuranceSettings,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, type BadgeTone,
  DataTable,
} from "../../components/ui";
import { Button } from "../../components/Button";
import { DateInput } from "../../components/DateInput";
import { fmtDateDMY, todayISO } from "../../dates";

type Flash = { flash?: string };

interface PeriodForm {
  name: string;
  effective_from: string;
  effective_to: string;
  min_base: string;
  max_base: string;
  employee_rate: string;
  employer_rate: string;
}

const EMPTY_FORM: PeriodForm = {
  name: "",
  effective_from: todayISO(),
  effective_to: "",
  min_base: "",
  max_base: "",
  employee_rate: "",
  employer_rate: "",
};

function formOf(period: InsurancePeriod): PeriodForm {
  return {
    name: period.name,
    effective_from: period.effective_from,
    effective_to: period.effective_to ?? "",
    min_base: period.insurance.min_base,
    max_base: period.insurance.max_base,
    employee_rate: period.insurance.employee_rate,
    employer_rate: period.insurance.employer_rate,
  };
}

/** حالة الفترة بالنسبة لتاريخ اليوم: سارية / منتهية / قادمة. */
function periodStatus(period: InsurancePeriod, today: string): string {
  if (period.effective_from > today) return "قادمة";
  if (period.effective_to && period.effective_to < today) return "منتهية";
  return "سارية";
}

/** لون شارة الفترة: سارية أخضر، قادمة كهرماني، منتهية رمادي. */
const PERIOD_TONE: Record<string, BadgeTone> = {
  سارية: "green",
  قادمة: "amber",
  منتهية: "grey",
};

export default function InsurancePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // صف التفاصيل عند الطلب: صف واحد مفتوح في كل مرة.
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const companyId = companyIdOf(user);
  const canEdit = hasPerm("hr:edit") && hasPerm("hr:create");
  const navigate = useNavigate();
  const location = useLocation();
  const [flash, setFlash] = useState<string | null>(() => (location.state as Flash | null)?.flash ?? null);

  const [settings, setSettings] = useState<InsuranceSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [mode, setMode] = useState<"view" | "new" | "edit">("view");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<PeriodForm>(EMPTY_FORM);

  const [employees, setEmployees] = useState<Employee[]>([]);
  const [previewEmployee, setPreviewEmployee] = useState("");
  const [previewDate, setPreviewDate] = useState(todayISO());
  const [preview, setPreview] = useState<InsurancePreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const today = todayISO();

  const load = async () => {
    setLoading(true);
    try {
      setSettings(await hrApi.insurance.get(companyId ?? 0));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل إعدادات التأمينات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  useEffect(() => {
    if (location.state) navigate(location.pathname, { replace: true, state: null });
  }, [location.pathname, location.state, navigate]);

  useEffect(() => {
    void (async () => {
      try {
        setEmployees(await apiGet<Employee[]>(`/hr/employees/?company=${companyId ?? 0}`));
      } catch {
        setEmployees([]);
      }
    })();
  }, [companyId]);

  const current = (settings?.periods ?? []).find((period) => period.id === settings?.current_id) ?? null;
  const editing = (settings?.periods ?? []).find((period) => period.id === editingId) ?? null;

  const startNew = () => {
    const last = settings?.periods[0] ?? null;
    setMode("new");
    setEditingId(null);
    setForm({
      ...EMPTY_FORM,
      effective_from: today,
      min_base: last?.insurance.min_base ?? "",
      max_base: last?.insurance.max_base ?? "",
      employee_rate: last?.insurance.employee_rate ?? "",
      employer_rate: last?.insurance.employer_rate ?? "",
    });
  };

  const startEdit = (period: InsurancePeriod) => {
    setMode("edit");
    setEditingId(period.id);
    setForm(formOf(period));
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const body = {
        name: form.name || undefined,
        effective_from: form.effective_from,
        effective_to: form.effective_to || null,
        min_base: form.min_base,
        max_base: form.max_base,
        employee_rate: form.employee_rate,
        employer_rate: form.employer_rate,
      };
      if (mode === "edit" && editingId) {
        await hrApi.insurance.update(editingId, body);
        setFlash("تم حفظ تعديل فترة التأمينات.");
      } else {
        await hrApi.insurance.create(body);
        setFlash("تمت إضافة فترة تأمينات جديدة بتاريخ سريانها.");
      }
      setMode("view");
      setEditingId(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ فترة التأمينات");
    } finally {
      setSaving(false);
    }
  };

  const runPreview = async () => {
    if (!previewEmployee) return;
    setPreviewError(null);
    try {
      setPreview(await hrApi.insurance.preview(Number(previewEmployee), previewDate));
    } catch (err) {
      setPreview(null);
      setPreviewError(err instanceof Error ? err.message : "تعذّر حساب المعاينة");
    }
  };

  const field = (key: keyof PeriodForm) => ({
    value: form[key],
    onChange: (event: { target: { value: string } }) =>
      setForm((previous) => ({ ...previous, [key]: event.target.value })),
  });

  return (
    <div>
      <PageHeader
        title="إعدادات التأمينات الاجتماعية"
        subtitle="حدود الأجر التأميني ونسب الموظف وصاحب العمل — كل تعديل يُحفظ كفترة سريان مؤرخة"
      />

      {flash && (
        <div className="success-box" role="status">
          {flash}
        </div>
      )}
      <ErrorBox message={error} />

      {loading ? (
        <Loading />
      ) : (
        <>
          <Card title="الفترة السارية الآن">
            {current ? (
              <>
                <div className="form-grid">
                  <div className="field">
                    <span>الحد الأدنى لأجر التأمين</span>
                    <strong>{fmtMoney(current.insurance.min_base)}</strong>
                  </div>
                  <div className="field">
                    <span>الحد الأقصى لأجر التأمين</span>
                    <strong>{fmtMoney(current.insurance.max_base)}</strong>
                  </div>
                  <div className="field">
                    <span>نسبة حصة الموظف</span>
                    <strong>{current.insurance.employee_rate ?? "—"}%</strong>
                  </div>
                  <div className="field">
                    <span>نسبة حصة صاحب العمل</span>
                    <strong>{current.insurance.employer_rate ?? "—"}%</strong>
                  </div>
                  <div className="field">
                    <span>سارية من</span>
                    <strong>{fmtDateDMY(current.effective_from)}</strong>
                  </div>
                  <div className="field">
                    <span>سارية حتى</span>
                    <strong>{current.effective_to ? fmtDateDMY(current.effective_to) : "مفتوحة"}</strong>
                  </div>
                </div>
                <p className="muted small" style={{ marginTop: "0.75rem" }}>
                  وعاء التأمين = الأجر التأميني في بيانات الموظف بعد تطبيق الحد الأدنى والأقصى، مضافًا إليه
                  البنود المعلّم عليها «يؤثر في أجر التأمين» فقط. المكافآت لا تدخل الوعاء.
                </p>
                {canEdit && (
                  <div className="form-actions">
                    {!current.locked && (
                      <Button variant="outline-secondary" type="button" onClick={() => startEdit(current)}>
                        تعديل الأرقام
                      </Button>
                    )}
                    <Button variant="primary" type="button" onClick={startNew}>
                      فترة جديدة بتاريخ سريان
                    </Button>
                  </div>
                )}
                {current.locked && (
                  <p className="muted small">
                    هذه الفترة استُخدمت في {current.linked_cycles} دورة مرتبات؛ أرقامها لا تُعدَّل بأثر رجعي —
                    أضف فترة جديدة بالنسب الجديدة.
                  </p>
                )}
              </>
            ) : (
              <p className="muted">لا توجد فترة تأمينات سارية اليوم. أضف فترة بتاريخ سريانها.</p>
            )}
          </Card>

          {mode !== "view" && (
            <Card title={mode === "edit" ? "تعديل فترة التأمينات" : "فترة تأمينات جديدة"}>
              <form onSubmit={save}>
                <div className="form-grid">
                  <label className="field">
                    <span>سارية من *</span>
                    <DateInput value={form.effective_from} onChange={(value) => setForm({ ...form, effective_from: value })} required />
                  </label>
                  <label className="field">
                    <span>سارية حتى (فارغ = مفتوحة)</span>
                    <DateInput value={form.effective_to} onChange={(value) => setForm({ ...form, effective_to: value })} />
                  </label>
                  <label className="field">
                    <span>الحد الأدنى لأجر التأمين *</span>
                    <input type="number" step="0.01" min="0" required {...field("min_base")} />
                  </label>
                  <label className="field">
                    <span>الحد الأقصى لأجر التأمين *</span>
                    <input type="number" step="0.01" min="0" required {...field("max_base")} />
                  </label>
                  <label className="field">
                    <span>نسبة حصة الموظف % *</span>
                    <input type="number" step="0.01" min="0" max="100" required {...field("employee_rate")} />
                  </label>
                  <label className="field">
                    <span>نسبة حصة صاحب العمل % *</span>
                    <input type="number" step="0.01" min="0" max="100" required {...field("employer_rate")} />
                  </label>
                  <label className="field field-wide">
                    <span>اسم الفترة (اختياري)</span>
                    <input {...field("name")} placeholder="تأمينات 2027" />
                  </label>
                </div>
                <p className="muted small">
                  الفترات لا تتداخل: أغلق الفترة السابقة بتاريخ نهاية أولًا. أي دورة مرتبات تقرأ الفترة الواقعة
                  في تاريخها.
                </p>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={saving}>
                    {saving ? "جارٍ الحفظ…" : "حفظ"}
                  </Button>
                  <Button
                    variant="outline-secondary"
                    type="button"
                    onClick={() => {
                      setMode("view");
                      setEditingId(null);
                    }}
                  >
                    إلغاء
                  </Button>
                </div>
              </form>
              {mode === "edit" && editing?.locked && (
                <p className="muted small">الفترة مستخدمة في دورات — يُسمح بتعديل تاريخ النهاية فقط.</p>
              )}
            </Card>
          )}

          <Card title="فترات التأمينات">
            <DataTable
              columns={[
                         {
                  key: "c1",
                  header: "سارية من",
                  className: "nowrap",
                  render: (period) => fmtDateDMY(period.effective_from),
                },
                         {
                  key: "c2",
                  header: "سارية حتى",
                  className: "nowrap",
                  render: (period) => period.effective_to ? fmtDateDMY(period.effective_to) : "—",
                },
                         {
                  key: "c3",
                  header: "الحد الأدنى",
                  numeric: true,
                  render: (period) => fmtMoney(period.insurance.min_base),
                },
                         {
                  key: "c4",
                  header: "الحد الأقصى",
                  numeric: true,
                  render: (period) => fmtMoney(period.insurance.max_base),
                },
                         {
                  key: "c5",
                  header: "نسبة الموظف",
                  numeric: true,
                  render: (period) => <>{period.insurance.employee_rate}%</>,
                },
                         {
                  key: "c8",
                  header: "الحالة",
                  render: (period) => (
                    <StatusBadge tone={PERIOD_TONE[periodStatus(period, today)] ?? "grey"} dot>
                      {periodStatus(period, today)}
                    </StatusBadge>
                  ),
                },
                         {
                  key: "actions",
                  header: "إجراءات",
                  width: "8rem",
                  render: (period) => (
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      aria-expanded={expandedId === period.id}
                      aria-controls={`insurance-period-detail-${period.id}`}
                      onClick={() => setExpandedId(expandedId === period.id ? null : period.id)}
                    >
                      {expandedId === period.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  ),
                },
                       ]}
              rows={settings?.periods ?? []}
        renderDetailRow={(period) =>
          expandedId === period.id ? (
          <div id={`insurance-period-detail-${period.id}`} className="muted small" style={{ display: "flex", flexWrap: "wrap", gap: "1.25rem" }}>
            <span>نسبة صاحب العمل: <strong>{<>{period.insurance.employer_rate ?? "—"}%</>}</strong></span>
            <span>دورات مرتبطة: <strong>{period.linked_cycles ?? "—"}</strong></span>
          </div>
          ) : null
        }
              rowKey={(period) => period.id}
  tableClassName="table--mobile-cards"
/>
          </Card>

          <Card title="الربط ببنود المرتب">
            <DataTable
              columns={[
                {
                  key: "c1",
                  header: "البند",
                  render: (component) => <>{component.code} — {component.name_ar}</>,
                },
                {
                  key: "c2",
                  header: "طريقة الاحتساب",
                  render: (component) => (
                    component.method === "employee_insurance"
                     ? "تأمينات الموظف حسب القواعد"
                     : "تأمينات صاحب العمل حسب القواعد"
                  ),
                },
                { key: "c3", header: "يقرأ من", render: () => "الفترة السارية في تاريخ الدورة" },
                {
                  key: "c4",
                  header: "الحالة",
                  render: (component) => (
                    <StatusBadge tone={component.is_active ? "green" : "grey"} dot>
                      {component.is_active ? "نشط" : "موقوف"}
                    </StatusBadge>
                  ),
                },
              ]}
              rows={current?.components ?? []}
              rowKey={(component) => component.id}
  tableClassName="table--mobile-cards"
/>
            <p className="muted small">
              نسبة هذين البندين لا تُكتب فيهما: تُقرأ من إعدادات التأمينات أعلاه، وأساسهما مقفول على الأجر
              التأميني بعد الحدين.
            </p>
          </Card>

          <Card title="معاينة على الخادم">
            <div className="form-grid">
              <label className="field">
                <span>موظف</span>
                <select value={previewEmployee} onChange={(event) => setPreviewEmployee(event.target.value)}>
                  <option value="">— اختر موظفًا —</option>
                  {employees.map((employee) => (
                    <option key={employee.id} value={String(employee.id)}>
                      {employee.code} — {employee.full_name_ar}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>تاريخ الاحتساب</span>
                <DateInput value={previewDate} onChange={setPreviewDate} />
              </label>
            </div>
            <ErrorBox message={previewError} />
            <div className="form-actions">
              <Button variant="outline-secondary" type="button" onClick={runPreview} disabled={!previewEmployee}>
                احسب المعاينة
              </Button>
            </div>
            {preview && (
              <div style={{ marginTop: "0.75rem" }}>
                <DataTable
                  searchable={false}
                  columns={[
                    { key: "c1", header: "البند", text: true, render: (row) => row.label },
                    { key: "c2", header: "القيمة", numeric: true, render: (row) => row.value },
                  ]}
                  rows={[
                    { label: "الأجر التأميني", value: fmtMoney(preview.insurance_wage) },
                    {
                      label: `الوعاء بعد الحدين (${fmtMoney(preview.min_base)} — ${fmtMoney(preview.max_base)})`,
                      value: fmtMoney(preview.base),
                    },
                    { label: `حصة الموظف (${preview.employee_rate ?? "—"}%)`, value: fmtMoney(preview.employee_share) },
                    { label: `حصة صاحب العمل (${preview.employer_rate ?? "—"}%)`, value: fmtMoney(preview.employer_share) },
                  ]}
                  rowKey={(row) => row.label}
                  tableClassName="table--mobile-cards"
                />
                {/* بند ١١: التحذير كان في الـAPI وحده — القسط المعروض هنا
                    ناقص عن التزام الشركة الحقيقي بلا أي إشارة في الشاشة. */}
                {preview.wage_warning ? (
                  <div className="alert alert-warning" role="alert" style={{ marginTop: "0.75rem" }}>
                    الأجر التأميني {fmtMoney(preview.insurance_wage)} لا يغطي البدلات المستمرة (
                    {fmtMoney(preview.wage_warning.allowances)}) — المتوقع{" "}
                    {fmtMoney(preview.wage_warning.expected_wage)} والفرق{" "}
                    {fmtMoney(preview.wage_warning.wage_gap)} شهريًا (
                    {fmtMoney(preview.wage_warning.monthly_gap)} على القسط).
                  </div>
                ) : null}
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
