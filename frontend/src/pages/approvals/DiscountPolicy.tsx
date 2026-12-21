// سياسة اعتماد الخصومات: حد نسبة وحد مبلغ لكل نوع مستند، لكل شركة.
// تجاوز أي حد يتطلب طلب اعتماد مالي معتمدًا قبل الترحيل، وإلا رُفض
// الترحيل برسالة واضحة بالسبب. بلا سياسة = بلا حد (لا حظر).
import { useEffect, useState, type FormEvent } from "react";
import { apiGet, apiPut, companyIdOf } from "./api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";

interface DiscountPolicy {
  sales_max_discount_pct: string | null;
  sales_max_discount_amount: string | null;
  purchase_max_discount_pct: string | null;
  purchase_max_discount_amount: string | null;
  order_max_discount_pct: string | null;
  order_max_discount_amount: string | null;
  payment_max_discount_pct: string | null;
  payment_max_discount_amount: string | null;
  sales_manager_discount_pct: string | null;
  sales_manager_discount_amount: string | null;
  line_max_discount_pct: string | null;
  approval_validity_mode: "NONE" | "HOURS" | "SAME_DAY";
  approval_validity_hours: number | null;
  is_active: boolean;
}

const FIELDS: {
  key: keyof DiscountPolicy;
  label: string;
  kind: "pct" | "amount";
}[] = [
  { key: "sales_max_discount_pct", label: "حد نسبة خصم فاتورة البيع %", kind: "pct" },
  { key: "sales_max_discount_amount", label: "حد مبلغ خصم فاتورة البيع", kind: "amount" },
  { key: "purchase_max_discount_pct", label: "حد نسبة خصم فاتورة الشراء %", kind: "pct" },
  { key: "purchase_max_discount_amount", label: "حد مبلغ خصم فاتورة الشراء", kind: "amount" },
  { key: "order_max_discount_pct", label: "حد نسبة خصم أمر الشراء %", kind: "pct" },
  { key: "order_max_discount_amount", label: "حد مبلغ خصم أمر الشراء", kind: "amount" },
  { key: "payment_max_discount_pct", label: "حد نسبة خصم الدفعة %", kind: "pct" },
  { key: "payment_max_discount_amount", label: "حد مبلغ خصم الدفعة", kind: "amount" },
  // الطبقة الثانية: فوق الحد ده ما يعتمدهوش إلا حامل «اعتماد فوق حد المدير».
  { key: "sales_manager_discount_pct", label: "حد نسبة خصم البيع لاعتماد المدير %", kind: "pct" },
  { key: "sales_manager_discount_amount", label: "حد مبلغ خصم البيع لاعتماد المدير", kind: "amount" },
  // حد خصم السطر: بيتقاس على السطر نفسه مش على إجمالي الفاتورة.
  { key: "line_max_discount_pct", label: "حد نسبة خصم السطر %", kind: "pct" },
];

// (١٧ ديسمبر ٢٠٢٦) الخادم يطبّق حدود فاتورة البيع وحدها: فاتورة الشراء وأمر
// الشراء ودفعة المورد ليس لها حقل خصم في الموديل أصلًا، فأي حد فيها كان
// يعطي إحساسًا بحماية غير موجودة. تُعرض حدود البيع فقط، وتُعاد القيم الأخرى
// كما هي بلا تغيير حتى لا نمسّ عقد الخادم.
const VISIBLE_FIELDS = FIELDS.filter(
  (f) => String(f.key).startsWith("sales_") || f.key === "line_max_discount_pct",
);
const HIDDEN_FIELDS = FIELDS.filter(
  (f) => !String(f.key).startsWith("sales_") && f.key !== "line_max_discount_pct",
);

export function DiscountPolicyPage() {
  const { user } = useAuth();
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const canEdit = hasPerm("approvals:view") && hasCompanyPerm("approvals:edit");
  const companyId = companyIdOf(user);

  const [form, setForm] = useState<Record<string, string>>({});
  const [isActive, setIsActive] = useState(true);
  // صلاحية الاعتماد: بعد المدة دي الاعتماد ما يغطيش ترحيل.
  const [validityMode, setValidityMode] = useState<"NONE" | "HOURS" | "SAME_DAY">("NONE");
  const [validityHours, setValidityHours] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);

  const policy = useLoad<DiscountPolicy | null>(
    async () => apiGet<DiscountPolicy | null>(`/approvals/policy/?company=${companyId}`),
    [companyId],
  );

  useEffect(() => {
    if (policy.data && !loaded) {
      const next: Record<string, string> = {};
      for (const f of FIELDS) {
        const v = policy.data[f.key];
        next[f.key] = v == null ? "" : String(v);
      }
      setForm(next);
      setIsActive(policy.data.is_active);
      setValidityMode(policy.data.approval_validity_mode ?? "NONE");
      setValidityHours(
        policy.data.approval_validity_hours == null ? "" : String(policy.data.approval_validity_hours),
      );
      setLoaded(true);
    }
  }, [policy.data, loaded]);

  const setField = (key: string, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canEdit || !companyId) return;
    if (
      !window.confirm(
        `حفظ سياسة الخصم${isActive ? " (مفعّلة)" : " (موقوفة)"}؟ السياسة تطبّق على كل الشركة وتغيّر حدود الخصم المسموح بها في الفواتير.`,
      )
    )
      return;
    setFormError(null);
    setSaved(false);
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        company: companyId,
        is_active: isActive,
        approval_validity_mode: validityMode,
        approval_validity_hours:
          validityMode === "HOURS" && validityHours !== "" ? Number(validityHours) : null,
      };
      for (const f of VISIBLE_FIELDS) {
        const raw = form[f.key];
        body[f.key] = raw === "" || raw == null ? null : raw;
      }
      // الحقول المخفية تُعاد بقيمها الحالية كما هي (بلا عرض ولا تغيير).
      for (const f of HIDDEN_FIELDS) {
        body[f.key] = policy.data?.[f.key] ?? null;
      }
      await apiPut<DiscountPolicy>("/approvals/policy/", body);
      setSaved(true);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ السياسة");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="سياسة اعتماد الخصومات"
        subtitle="حد نسبة وحد مبلغ لخصم فاتورة البيع. تجاوز أي حد يتطلب طلب اعتماد مالي معتمدًا قبل الترحيل. فارغ = بلا حد على هذا البعد، وبلا سياسة أصلًا = بلا حظر"
      />
      <Card title="حدود الخصم المسموح بها">
        {policy.loading ? (
          <Loading />
        ) : policy.error ? (
          <ErrorBox message={policy.error} />
        ) : (
          <form onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>صلاحية الاعتماد</span>
                <select
                  value={validityMode}
                  onChange={(e) =>
                    setValidityMode(e.target.value as "NONE" | "HOURS" | "SAME_DAY")
                  }
                >
                  <option value="NONE">بلا انتهاء</option>
                  <option value="SAME_DAY">حتى نهاية اليوم</option>
                  <option value="HOURS">عدد ساعات</option>
                </select>
              </label>
              {validityMode === "HOURS" && (
                <label className="field">
                  <span>عدد ساعات الصلاحية (1 – 168)</span>
                  <input
                    type="number"
                    min="1"
                    max="168"
                    value={validityHours}
                    onChange={(e) => setValidityHours(e.target.value)}
                  />
                </label>
              )}
              {VISIBLE_FIELDS.map((f) => (
                <label key={f.key} className="field">
                  <span>{f.label}</span>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    max={f.kind === "pct" ? "100" : undefined}
                    value={form[f.key] ?? ""}
                    onChange={(e) => setField(f.key, e.target.value)}
                    disabled={!canEdit}
                  />
                </label>
              ))}
              <label className="field">
                <span>السياسة مفعّلة</span>
                <select
                  value={isActive ? "yes" : "no"}
                  onChange={(e) => setIsActive(e.target.value === "yes")}
                  disabled={!canEdit}
                >
                  <option value="yes">نعم</option>
                  <option value="no">لا</option>
                </select>
              </label>
              <div className="form-actions">
                <Button variant="primary" type="submit" disabled={!canEdit || saving}>
                  {saving ? "جارٍ الحفظ…" : "حفظ السياسة"}
                </Button>
              </div>
            </div>
            {formError && <ErrorBox message={formError} />}
            {saved && <p className="muted">تم حفظ السياسة.</p>}
          </form>
        )}
      </Card>
    </div>
  );
}
