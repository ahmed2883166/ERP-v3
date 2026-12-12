import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Employee, type TreasuryAccount } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";

// تسوية نهاية خدمة مسجلة ومُرحَّلة بخطوات صريحة (فجوة HR 7).

interface Settlement {
  id: number; employee_name: string; employee_code: string; termination_date: string;
  reason: string; status: string; years_of_service: string; months_due: string;
  salary_snapshot: string; eos_amount: string; unused_leave_days: string;
  unused_leave_amount: string; loan_deduction: string; net_amount: string;
  journal_entry: number | null;
}

const STATUS: Record<string, string> = {
  draft: "مسودة", posted: "مرحّلة", paid: "تم الصرف", reversed: "معكوسة",
};
const REASONS: Record<string, string> = {
  resignation: "استقالة", retirement: "إحالة للمعاش", termination: "إنهاء خدمة", contract_end: "انتهاء عقد",
};

export default function EndOfServicePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/end-of-service/new"));
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create");
  const canPost = hasPerm("hr:post");
  const canReverse = hasPerm("hr:reverse");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const settlements = useLoad<Settlement[]>(() => apiGet(`/hr/eos-settlements/?company=${companyId}`), [companyId, reloadKey]);
  const employees = useLoad<Employee[]>(() => apiGet(`/hr/employees/?company=${companyId}`), [companyId]);
  const treasury = useLoad<TreasuryAccount[]>(() => apiGet(`/treasury/accounts/?company=${companyId}`), [companyId]);

  // الصرف: اختيار حساب الخزينة يظهر داخل الصف نفسه عند الضغط على «صرف الصافي».
  const [payFor, setPayFor] = useState<number | null>(null);
  const [employee, setEmployee] = useState("");
  const [terminationDate, setTerminationDate] = useState(todayISO());
  const [reason, setReason] = useState("resignation");
  const [unusedDays, setUnusedDays] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");

  const run = async (fn: () => Promise<unknown>) => {
    setError(null); setBusy(true);
    try { await fn(); setReloadKey((k) => k + 1); }
    catch (err) { setError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء"); }
    finally { setBusy(false); }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await apiPost("/hr/eos-settlements/", {
        employee: Number(employee), termination_date: terminationDate, reason,
        unused_leave_days: unusedDays === "" ? null : Number(unusedDays),
      });
      setEmployee(""); setUnusedDays("");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/end-of-service");
    });
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "تسوية نهاية خدمة جديدة" : "تسويات نهاية الخدمة"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "مسودة بلقطات كاملة، ثم ترحيل صريح، ثم صرف من الخزينة — لا شيء تلقائيًا"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/hr/end-of-service">← رجوع للقائمة</Link>
        </div>
      )}
      <ErrorBox message={error} />
      {isNew && canCreate && (
        <Card title="بيانات التسوية">
          <form className="form-grid" onSubmit={submit}>
            <label className="field"><span>الموظف *</span>
              <select value={employee} onChange={(e) => setEmployee(e.target.value)} required>
                <option value="">— اختر الموظف —</option>
                {(employees.data ?? []).map((emp) => (
                  <option key={emp.id} value={String(emp.id)}>{emp.full_name_ar} ({emp.code})</option>
                ))}
              </select></label>
            <label className="field"><span>تاريخ انتهاء الخدمة *</span><DateInput value={terminationDate} onChange={(v) => setTerminationDate(v)} required /></label>
            <label className="field"><span>السبب</span>
              <select value={reason} onChange={(e) => setReason(e.target.value)}>
                {Object.entries(REASONS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select></label>
            <label className="field"><span>أيام إجازة غير مستخدمة (فارغ = الرصيد)</span><input type="number" step="0.5" min="0" value={unusedDays} onChange={(e) => setUnusedDays(e.target.value)} /></label>
            <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إنشاء مسودة التسوية</button></div>
            <Link className="btn btn-outline-secondary" to="/hr/end-of-service">رجوع للقائمة</Link>
          </form>
          <p className="muted small">المكافأة حسب دولة الشركة وسبب الانتهاء: السعودية نصف شهر لأول 5 سنوات ثم شهر كامل مع تخفيض الاستقالة (لا شيء قبل سنتين، ثلث حتى 5، ثلثان دون 10)؛ ومصر لا مكافأة عامة — حالات قانون 14/2025 فقط (ما بعد الستين م172، وعقد محدد فوق 5 سنوات أنهاه صاحب العمل م154). على الراتب الساري وقت الانتهاء، زائد بدل الإجازات ناقص السلف.</p>
        </Card>
      )}
      {!isNew && (
        <>
      <Card title="التسويات">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-primary" to="/hr/end-of-service/new">+ جديد</Link>
        </div>
        {settlements.loading ? <Loading /> : settlements.error ? <ErrorBox message={settlements.error} /> : (settlements.data ?? []).length === 0 ? (
          <p className="muted">لا توجد تسويات نهاية خدمة بعد.</p>
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>الموظف</th><th>الانتهاء</th><th>الخدمة</th><th>المكافأة</th><th>بدل إجازات</th><th>خصم سلف</th><th>الصافي</th><th>الحالة</th><th>إجراءات</th></tr></thead>
            <tbody>
              {(settlements.data ?? []).map((s) => (
                <tr key={s.id}>
                  <td>{s.employee_name} ({s.employee_code})</td>
                  <td>{fmtDateDMY(s.termination_date)}</td>
                  <td>{s.years_of_service} سنة / {s.months_due} شهر</td>
                  <td>{fmtMoney(s.eos_amount)}</td>
                  <td>{fmtMoney(s.unused_leave_amount)} ({s.unused_leave_days} يوم)</td>
                  <td>{fmtMoney(s.loan_deduction)}</td>
                  <td><strong>{fmtMoney(s.net_amount)}</strong></td>
                  <td>{STATUS[s.status] ?? s.status}</td>
                  <td>
                    {s.status === "draft" && canPost && (
                      <button className="btn btn-sm btn-primary" disabled={busy}
                        onClick={() => { if (window.confirm("ترحيل التسوية ينهي خدمة الموظف ويصفّي سلفه ويرحّل القيد. متابعة؟")) void run(() => apiPost(`/hr/eos-settlements/${s.id}/post/`, {})); }}>
                        ترحيل
                      </button>
                    )}{" "}
                    {s.status === "posted" && canPost && payFor !== s.id && (
                      <button className="btn btn-sm btn-primary" disabled={busy}
                        onClick={() => { setTreasuryAccount(""); setPayFor(s.id); }}>
                        صرف الصافي
                      </button>
                    )}{" "}
                    {(s.status === "posted" || s.status === "paid") && canReverse && (
                      <button className="btn btn-sm" disabled={busy}
                        onClick={() => { if (window.confirm("عكس آخر مرحلة (الصرف ثم الترحيل)؟")) void run(() => apiPost(`/hr/eos-settlements/${s.id}/reverse/`, {})); }}>
                        عكس
                      </button>
                    )}
                  </td>
                </tr>
              ))}
              {payFor != null && (settlements.data ?? []).some((x) => x.id === payFor) && (
                <tr>
                  <td colSpan={9}>
                    <div className="form-grid" style={{ alignItems: "end" }}>
                      <label className="field">
                        <span>حساب الخزينة للصرف</span>
                        <select
                          value={treasuryAccount}
                          onChange={(e) => setTreasuryAccount(e.target.value)}
                          style={{ minWidth: "20rem" }}
                        >
                          <option value="">— اختر حساب الخزينة —</option>
                          {(treasury.data ?? []).map((t) => <option key={t.id} value={String(t.id)}>{t.name}</option>)}
                        </select>
                      </label>
                      <div className="form-actions">
                        <button
                          className="btn btn-primary"
                          type="button"
                          disabled={busy || !treasuryAccount}
                          onClick={() => {
                            const id = payFor;
                            void run(async () => {
                              await apiPost(`/hr/eos-settlements/${id}/pay/`, { treasury_account: Number(treasuryAccount) });
                              setPayFor(null);
                              setTreasuryAccount("");
                            });
                          }}
                        >
                          تأكيد الصرف
                        </button>
                        <button className="btn btn-outline-secondary" type="button" onClick={() => { setPayFor(null); setTreasuryAccount(""); }}>
                          إلغاء
                        </button>
                      </div>
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table></div>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
