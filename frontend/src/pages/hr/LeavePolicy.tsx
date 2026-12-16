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
              </tbody>
            </table>
          </div>
          <p className="muted" style={{ marginTop: "0.5rem" }}>
            الافتراضي: 21 يومًا سنوية، 7 مرضية، 6 طارئة.
          </p>
        </Card>
      )}
    </div>
  );
}
