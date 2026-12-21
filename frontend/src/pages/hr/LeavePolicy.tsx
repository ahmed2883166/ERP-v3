import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPut, companyIdOf, type LeavePolicy } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader } from "../../components/ui";
import { Button } from "../../components/Button";
import { usePermissions } from "../../permissions";

// سياسة الإجازات شاشة مستقلة: عرض للسياسة الحالية، وشاشة تعديل لوحدها،
// وبعد الحفظ رجوع للقائمة مع رسالة نجاح — نفس نمط باقي الشاشات.

type Flash = { flash?: string; warnings?: string[] };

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
  // إجازات-٣: تحذيرات الحفظ (رفع/خفض الاستحقاق) كانت ترجع من API
  // وتُبتلع — تُمرَّر مع رسالة النجاح وتُعرض على القائمة.
  const flashWarnings = (location.state as Flash | null)?.warnings ?? [];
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
  // HR-13: سقف الترحيل وأول سنة يُرحَّل منها — الحقلان كانا في الموديل
  // والحساب وغائبين عن الـAPI، فالميزة كانت ميتة من الشاشة.
  const [carryoverMax, setCarryoverMax] = useState("");
  const [carryoverYear, setCarryoverYear] = useState("");
  // مقفول افتراضيًا: أي شركة موجودة تفضل على «الإجازة المتراكمة تُدفع
  // كاملة عند نهاية الخدمة» حتى يُفعّله المستخدم صريحًا.
  const [capAffectsEos, setCapAffectsEos] = useState(false);
  // إجازات-7: شرائح أجر المرضية كانت في الـAPI بلا حقول شاشة.
  const [sickDaysFirst, setSickDaysFirst] = useState("");
  const [sickRateFirst, setSickRateFirst] = useState("");
  const [sickDaysSecond, setSickDaysSecond] = useState("");
  const [sickRateSecond, setSickRateSecond] = useState("");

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
    // null يبقى فراغًا في الخادم والواجهة — لا يتحول إلى "null" نصًّا.
    setCarryoverMax(policy.carryover_max_days == null ? "" : String(policy.carryover_max_days));
    setCarryoverYear(policy.carryover_start_year == null ? "" : String(policy.carryover_start_year));
    setCapAffectsEos(policy.cap_applies_to_settlement === true);
    setSickDaysFirst(String(policy.sick_paid_days_first ?? 90));
    setSickRateFirst(String(policy.sick_first_rate ?? 75));
    setSickDaysSecond(String(policy.sick_paid_days_second ?? 90));
    setSickRateSecond(String(policy.sick_second_rate ?? 85));
  }, [isEdit, policy]);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!canEditPolicy) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await apiPut<LeavePolicy>(`/hr/leave-policy/?company=${companyId}`, {
        annual_days: Number(annual || policy?.annual_days || 21),
        sick_days: Number(sick || policy?.sick_days || 7),
        emergency_days: Number(emergency || policy?.emergency_days || 6),
        long_service_years: Number(longYears || policy?.long_service_years || 0),
        long_service_annual_days: Number(longDays || policy?.long_service_annual_days || 0),
        long_service_age: Number(longAge || policy?.long_service_age || 0),
        // فراغ ≠ صفر: الفراغ يُرسَل null («بلا سقف»)، والصفر يُرسَل 0
        // («لا ترحيل»). تحويل الفراغ إلى 0 كان يوقف الترحيل بلا قصد.
        carryover_max_days: carryoverMax.trim() === "" ? null : Number(carryoverMax),
        carryover_start_year: carryoverYear.trim() === "" ? null : Number(carryoverYear),
        // boolean صريح: الفاضي أو undefined لا يصبح true أبدًا.
        cap_applies_to_settlement: capAffectsEos === true,
        sick_paid_days_first: Number(sickDaysFirst || policy?.sick_paid_days_first || 90),
        sick_first_rate: Number(sickRateFirst || policy?.sick_first_rate || 75),
        sick_paid_days_second: Number(sickDaysSecond || policy?.sick_paid_days_second || 90),
        sick_second_rate: Number(sickRateSecond || policy?.sick_second_rate || 85),
      });
      await load();
      navigate("/hr/leave-policy", {
        state: { flash: "تم حفظ سياسة الإجازات.", warnings: saved.warnings ?? [] },
      });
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
              <span>أيام المرضية بأجر الشريحة الأولى</span>
              <input type="number" min="0" step="1" value={sickDaysFirst} onChange={(e) => setSickDaysFirst(e.target.value)} />
              <small className="muted">صفر = بلا سقف للشريحة.</small>
            </label>
            <label className="field">
              <span>نسبة أجر الشريحة الأولى (٪)</span>
              <input type="number" min="0" max="100" step="0.01" value={sickRateFirst} onChange={(e) => setSickRateFirst(e.target.value)} />
            </label>
            <label className="field">
              <span>أيام المرضية بأجر الشريحة الثانية</span>
              <input type="number" min="0" step="1" value={sickDaysSecond} onChange={(e) => setSickDaysSecond(e.target.value)} />
              <small className="muted">بعدها المرضية بلا أجر. صفر = بلا سقف للشريحة.</small>
            </label>
            <label className="field">
              <span>نسبة أجر الشريحة الثانية (٪)</span>
              <input type="number" min="0" max="100" step="0.01" value={sickRateSecond} onChange={(e) => setSickRateSecond(e.target.value)} />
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
            {/* الحقلان والنص المشترك في بلوك بعرض الصف: النص يحكم الاثنين،
                فوضعه كسطر عادي وسط الشبكة كان يخليه يبان تابعًا لعمود واحد. */}
            <div style={{ gridColumn: "1 / -1" }}>
              <div className="form-grid">
                <label className="field">
                  <span>سقف ترحيل الإجازة السنوية</span>
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    value={carryoverMax}
                    onChange={(e) => setCarryoverMax(e.target.value)}
                    placeholder="بلا سقف"
                  />
                  <small className="muted">أقصى عدد أيام تُرحَّل للسنة الجديدة. صفر = لا ترحيل، وفراغ = بلا سقف.</small>
                </label>
                <label className="field">
                  <span>أول سنة يُرحَّل منها</span>
                  <input
                    type="number"
                    min="2000"
                    max="2100"
                    step="1"
                    value={carryoverYear}
                    onChange={(e) => setCarryoverYear(e.target.value)}
                    placeholder="2026"
                  />
                </label>
              </div>
              <p className="muted" style={{ marginTop: "0.5rem" }}>
                الترحيل يبدأ من السنة دي ومش بيرجع لورا.
              </p>
              <label className="field" style={{ marginTop: "0.5rem" }}>
                <span>سقف الترحيل يمسّ بدل نهاية الخدمة</span>
                {/* في RTL مربع الاختيار لازم يسبق النص في الترتيب ليجي على
                    يمينه (أول العنصر) — كان شمال النص. */}
                <div className="form-check" dir="rtl">
                  <input
                    id="carryover-cap-eos"
                    className="form-check-input"
                    type="checkbox"
                    checked={capAffectsEos}
                    onChange={(e) => setCapAffectsEos(e.target.checked)}
                  />
                  <label className="form-check-label" htmlFor="carryover-cap-eos">
                    {capAffectsEos ? "مفعّل" : "مقفول"}
                  </label>
                </div>
                {capAffectsEos ? (
                  <small style={{ color: "var(--warning)" }}>
                    تفعيله بيقلّل مستحقات الموظف. راجع قانون العمل قبل ما تشغّله.
                  </small>
                ) : (
                  <small className="muted">الإجازة المتراكمة تُدفع كاملة عند نهاية الخدمة.</small>
                )}
              </label>
            </div>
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
          {flashWarnings.map((warning) => (
            <div key={warning} className="alert alert-warning" role="alert">
              {warning}
            </div>
          ))}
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
                    أجر المرضية: أول {policy?.sick_paid_days_first ?? 90} يوم بـ{policy?.sick_first_rate ?? 75}٪،
                    ثم {policy?.sick_paid_days_second ?? 90} يوم بـ{policy?.sick_second_rate ?? 85}٪، ثم بلا أجر
                  </td>
                  <td>—</td>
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
