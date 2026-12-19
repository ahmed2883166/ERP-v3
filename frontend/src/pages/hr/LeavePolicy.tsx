import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPut, companyIdOf, type LeavePolicy } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader } from "../../components/ui";
import { Button } from "../../components/Button";
import { usePermissions } from "../../permissions";

// سياسة الإجازات شاشة مستقلة: عرض للسياسة الحالية، وشاشة تعديل لوحدها،
// وبعد الحفظ رجوع للقائمة مع رسالة نجاح — نفس نمط باقي الشاشات.

type Flash = { flash?: string };

export function LeavePolicyPage() {
  // الشاشة كانت بلا فحص صلاحية: رابط التعديل وشاشة الحفظ تظهران لمن يملك
  // العرض فقط، والحفظ يرد 403 — الفحص هنا يمنع فتح نموذج لا يملك حفظه.
  const { hasPerm, hasCompanyPerm } = usePermissions();
  const canEditPolicy = hasPerm("hr:edit") && hasCompanyPerm("hr:edit");
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const location = useLocation();
  const flash = (location.state as Flash | null)?.flash ?? null;
  const isEdit = Boolean(useMatch("/hr/leave-policy/edit"));

  const [policy, setPolicy] = useState<LeavePolicy | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [annual, setAnnual] = useState("");
  const [sick, setSick] = useState("");
  const [emergency, setEmergency] = useState("");
  const [longYears, setLongYears] = useState("");
  const [longDays, setLongDays] = useState("");
  const [longAge, setLongAge] = useState("");

  const load = async () => {
    setLoading(true);
    try {
      const data = await apiGet<LeavePolicy>(`/hr/leave-policy/?company=${companyId}`);
      setPolicy(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل سياسة الإجازات");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId]);

  useEffect(() => {
    if (!isEdit || !policy) return;
    setAnnual(String(policy.annual_days));
    setSick(String(policy.sick_days));
    setEmergency(String(policy.emergency_days));
    setLongYears(String(policy.long_service_years ?? 10));
    setLongDays(String(policy.long_service_annual_days ?? 30));
    setLongAge(String(policy.long_service_age ?? 50));
  }, [isEdit, policy]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!canEditPolicy) return;
    setSaving(true);
    setError(null);
    try {
      await apiPut<LeavePolicy>(`/hr/leave-policy/?company=${companyId}`, {
        annual_days: Number(annual || policy?.annual_days || 21),
        sick_days: Number(sick || policy?.sick_days || 7),
        emergency_days: Number(emergency || policy?.emergency_days || 6),
        long_service_years: Number(longYears || policy?.long_service_years || 0),
        long_service_annual_days: Number(longDays || policy?.long_service_annual_days || 0),
        long_service_age: Number(longAge || policy?.long_service_age || 0),
      });
      await load();
      navigate("/hr/leave-policy", { state: { flash: "تم حفظ سياسة الإجازات." } });
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ سياسة الإجازات");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isEdit ? "تعديل سياسة الإجازات" : "سياسة الإجازات"}
        subtitle={
          isEdit
            ? "الاستحقاق السنوي لكل نوع — الحفظ يرجع للقائمة"
            : "الاستحقاق السنوي لكل نوع، ورصيد كل موظف = الاستحقاق − المعتمد في السنة"
        }
      />
      <ErrorBox message={error} />

      {loading ? (
        <Loading />
      ) : isEdit && !canEditPolicy ? (
        <Card title="بيانات السياسة">
          <p className="muted">تعديل سياسة الإجازات يحتاج صلاحية hr:edit في دور عام على مستوى الشركة.</p>
          <Link className="btn btn-outline-secondary" to="/hr/leave-policy">رجوع للسياسة</Link>
        </Card>
      ) : isEdit ? (
        <Card title="بيانات السياسة">
          <form className="form-grid" onSubmit={save}>
            <label className="field">
              <span>إجازة سنوية (يوم)</span>
              <input type="number" min="0" value={annual} onChange={(e) => setAnnual(e.target.value)} />
            </label>
            <label className="field">
              <span>إجازة مرضية (يوم)</span>
              <input type="number" min="0" value={sick} onChange={(e) => setSick(e.target.value)} />
            </label>
            <label className="field">
              <span>إجازة طارئة (يوم)</span>
              <input type="number" min="0" value={emergency} onChange={(e) => setEmergency(e.target.value)} />
            </label>
            <label className="field">
              <span>سنوات الخدمة للاستحقاق الأعلى</span>
              <input type="number" min="0" value={longYears} onChange={(e) => setLongYears(e.target.value)} />
              <small className="muted">بعد إتمامها يصبح الاستحقاق السنوي «الاستحقاق بعد سنوات الخدمة». صفر = بلا تصاعد.</small>
            </label>
            <label className="field">
              <span>الاستحقاق السنوي بعد سنوات الخدمة (يوم)</span>
              <input type="number" min="0" step="0.5" value={longDays} onChange={(e) => setLongDays(e.target.value)} />
            </label>
            <label className="field">
              <span>سن التصاعد (سنة)</span>
              <input type="number" min="0" value={longAge} onChange={(e) => setLongAge(e.target.value)} />
              <small className="muted">بلوغه يرفع الاستحقاق السنوي أيضًا. صفر = بلا تصاعد بالسن.</small>
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ السياسة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/hr/leave-policy">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      ) : (
        <Card title="السياسة الحالية">
          {canEditPolicy && (
            <div style={{ marginBottom: "0.75rem" }}>
              <Link className="btn btn-primary" to="/hr/leave-policy/edit">تعديل السياسة</Link>
            </div>
          )}
          {flash && <div className="alert alert-success">{flash}</div>}
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>نوع الإجازة</th>
                  <th>الاستحقاق السنوي (يوم)</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>سنوية</td>
                  <td>{policy?.annual_days ?? "—"}</td>
                </tr>
                <tr>
                  <td>مرضية</td>
                  <td>{policy?.sick_days ?? "—"}</td>
                </tr>
                <tr>
                  <td>طارئة</td>
                  <td>{policy?.emergency_days ?? "—"}</td>
                </tr>
                <tr>
                  <td>
                    سنوية بعد {policy?.long_service_years ?? 10} سنة خدمة
                    {Number(policy?.long_service_age ?? 0) > 0
                      ? ` أو سن ${policy?.long_service_age}`
                      : ""}
                  </td>
                  <td>{policy?.long_service_annual_days ?? "—"}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="muted" style={{ marginTop: "0.5rem" }}>
            الافتراضي: 21 يومًا سنوية، 7 مرضية، 6 طارئة. والسنوية تصبح 30 بعد إتمام 10 سنوات خدمة أو بلوغ سن 50
            (قانون العمل 12/2003 م47) — سنة إتمام العشر سنوات تُقسَّم بالأيام بين الاستحقاقين.
          </p>
        </Card>
      )}
    </div>
  );
}
