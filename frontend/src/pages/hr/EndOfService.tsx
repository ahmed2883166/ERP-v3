import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, companyIdOf, fmtMoney, type Employee, type TreasuryAccount } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { todayISO, fmtDateDMY } from "../../dates";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { JournalEntryCard, JournalInlineLink } from "../../components/JournalEntryCard";
import { labelOfStatus } from "../../labels";

// تسوية نهاية خدمة مسجلة ومُرحَّلة بخطوات صريحة (فجوة HR 7).

interface Settlement {
  id: number; employee_name: string; employee_code: string; termination_date: string;
  reason: string; status: string; years_of_service: string; months_due: string;
  salary_snapshot: string; eos_amount: string; unused_leave_days: string;
  unused_leave_amount: string; loan_deduction: string; net_amount: string;
  journal_entry: number | null;
}

// معاينة التسوية قبل الحفظ (HR-14): نفس محرك الحساب بلا ترحيل.
interface EosPreview {
  available_leave_days: number | string;
  unused_leave_days: number | string;
  unused_leave_amount?: number | string;
  years_of_service?: number | string;
  eos_amount?: number | string;
  net_amount?: number | string;
  warnings?: string[];
}

const STATUS: Record<string, string> = {
  draft: "مسودة", posted: "مرحّلة", paid: "تم الصرف", reversed: "معكوسة",
};
const REASONS: Record<string, string> = {
  resignation: "استقالة", retirement: "إحالة للمعاش", termination: "إنهاء خدمة", contract_end: "انتهاء عقد",
};

// الـpreview بيرجّع الـDecimal كنص ("12.00") — نحوّله لرقم قبل أي مقارنة أو عرض.
// فاضي أو null = القيمة مش محسوبة: منعرضهاش خالص (ممنوع «null» أو صفر مخترع).
function daysValue(v: number | string | null | undefined): number | null {
  if (v === null || v === undefined) return null;
  const raw = String(v).trim();
  if (raw === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

function fmtDays(n: number): string {
  return n.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

export default function EndOfServicePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/hr/end-of-service/new"));
  // كارت القيد المفتوح من عمود «القيد» في قائمة التسويات.
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const navigate = useNavigate();
  const canCreate = hasPerm("hr:create");
  const canPost = hasPerm("hr:post");
  // إعادة الاحتساب عملية تعديل في الباك إند (`hr/views.py:4393`).
  const canEdit = hasPerm("hr:edit");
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
  // أساس المادة 85 (استقالة بسبب موثق): يبقي المكافأة كاملة بلا تنقيص.
  const [article85Basis, setArticle85Basis] = useState("");
  const [unusedDays, setUnusedDays] = useState("");
  const [treasuryAccount, setTreasuryAccount] = useState("");
  // المعاينة تتبع الموظف/التاريخ/السبب، ورقم الأيام إن كتبه المستخدم.
  const [preview, setPreview] = useState<EosPreview | null>(null);
  const [previewFailed, setPreviewFailed] = useState(false);

  useEffect(() => {
    // أي تغيير في الموظف/التاريخ/السبب/الأيام يُفرّغ المعاينة فورًا: كانت
    // أرقام الموظف السابق تبقى معروضة أثناء المهلة القصيرة (٣٠٠ م.ث) وزمن
    // الطلب، فيُقرأ رصيد إجازاته ومكافأته على أنها للموظف الجديد.
    setPreview(null);
    setPreviewFailed(false);
    if (!employee || !terminationDate) {
      return;
    }
    let alive = true;
    // مهلة قصيرة: تغيير الموظف/التاريخ/السبب دفعة واحدة يبعت طلبًا واحدًا.
    const timer = setTimeout(() => {
      const q = new URLSearchParams({
        employee,
        termination_date: terminationDate,
        reason,
      });
      if (unusedDays.trim() !== "") q.set("unused_leave_days", unusedDays.trim());
      if (article85Basis) q.set("article_85_basis", article85Basis);
      apiGet<EosPreview>(`/hr/eos-settlements/preview/?${q.toString()}`)
        .then((data) => {
          if (!alive) return;
          setPreview(data);
          setPreviewFailed(false);
        })
        .catch(() => {
          if (!alive) return;
          // فشل المعاينة لا يعرض أرقامًا ولا صفرًا — تنبيه هادئ فقط.
          setPreview(null);
          setPreviewFailed(true);
        });
    }, 300);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [employee, terminationDate, reason, unusedDays, article85Basis]);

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
        article_85_basis: reason === "resignation" ? article85Basis : "",
        unused_leave_days: unusedDays === "" ? null : Number(unusedDays),
      });
      setEmployee(""); setUnusedDays("");
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/hr/end-of-service");
    });
  };

  const pvAvail = preview ? daysValue(preview.available_leave_days) : null;
  const pvPaid = preview ? daysValue(preview.unused_leave_days) : null;
  const pvHasValues = pvAvail !== null && pvPaid !== null;
  const pvDiffer = pvHasValues && pvAvail !== pvPaid;

  return (
    <div>
      <PageHeader
        title={isNew ? "تسوية نهاية خدمة جديدة" : "تسويات نهاية الخدمة"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "تصفية موظف عند نهاية خدمته: مسودة بلقطات كاملة، ثم ترحيل صريح، ثم صرف من الخزينة — ليست سداد تأمينات ولا تسوية التزامات شهرية"}
      />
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
            {reason === "resignation" && (
              <label className="field"><span>أساس المادة 85 (استقالة موثقة = مكافأة كاملة)</span>
                <select value={article85Basis} onChange={(e) => setArticle85Basis(e.target.value)}>
                  <option value="">— استقالة عادية (تنقيص حسب الخدمة) —</option>
                  <option value="employer_breach">إخلال صاحب العمل بالتزاماته</option>
                  <option value="marriage">زواج العاملة خلال ٦ أشهر من العقد</option>
                  <option value="childbirth">وضع العاملة خلال ٣ أشهر من العقد</option>
                  <option value="military">استدعاء للخدمة العسكرية</option>
                  <option value="court">حكم قضائي لصالح العامل</option>
                </select></label>
            )}
            <label className="field"><span>أيام إجازة غير مستخدمة (فارغ = الرصيد)</span><input type="number" step="0.5" min="0" value={unusedDays} onChange={(e) => setUnusedDays(e.target.value)} /></label>
            {employee && terminationDate && (
              <div style={{ gridColumn: "1 / -1" }}>
                {previewFailed ? (
                  <p className="muted small" style={{ margin: 0 }}>تعذّر حساب المعاينة — الأرقام مش معروضة.</p>
                ) : preview && pvHasValues ? (
                  <>
                    <p className="muted small" style={{ margin: 0 }}>
                      متاح للاستخدام: {fmtDays(pvAvail!)} يوم{" "}
                      <span className="muted">(بعد سقف الترحيل)</span>
                      {" · "}
                      المدفوع في التسوية: {fmtDays(pvPaid!)} يوم{" "}
                      <span className="muted">(الاستحقاق الكامل)</span>
                    </p>
                    {pvDiffer && (
                      <p className="muted small" style={{ margin: "0.25rem 0 0" }}>
                        سقف الترحيل بيمنع تكديس الإجازات، ومش بيقصّ المستحق عند نهاية الخدمة.
                      </p>
                    )}
                  </>
                ) : null}
              </div>
            )}
            <div className="form-actions"><button className="btn btn-primary" type="submit" disabled={busy}>إنشاء مسودة التسوية</button><Link className="btn btn-outline-secondary" to="/hr/end-of-service">رجوع للقائمة</Link></div>
            {(preview?.warnings ?? []).length > 0 && (
              <ul className="muted small" style={{ gridColumn: "1 / -1", margin: 0, paddingInlineStart: "1.2rem" }}>
                {(preview?.warnings ?? []).map((w) => <li key={w}>{w}</li>)}
              </ul>
            )}
          </form>
          <p className="muted small">المكافأة حسب دولة الشركة وسبب الانتهاء: السعودية نصف شهر لأول 5 سنوات ثم شهر كامل مع تخفيض الاستقالة (لا شيء قبل سنتين، ثلث حتى 5، ثلثان دون 10)؛ ومصر لا مكافأة عامة — حالات قانون 14/2025 فقط (ما بعد الستين م172، وعقد محدد فوق 5 سنوات أنهاه صاحب العمل م154). على الراتب الساري وقت الانتهاء، زائد بدل الإجازات ناقص السلف.</p>
        </Card>
      )}
      {!isNew && (
        <>
      <Card>
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/hr/end-of-service/new">+ جديد</CreateLink>
        </div>
        {settlements.loading ? <Loading /> : settlements.error ? <ErrorBox message={settlements.error} /> : (settlements.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد تسويات نهاية خدمة بعد." />
        ) : (
          <div className="table-wrap"><table className="table dense">
            <thead><tr><th>الموظف</th><th>الانتهاء</th><th>الخدمة</th><th className="num">المكافأة</th><th className="num">بدل إجازات</th><th className="num">خصم سلف</th><th className="num">الصافي</th><th>الحالة</th><th>إجراءات</th></tr></thead>
            <tbody>
              {(settlements.data ?? []).map((s) => (
                <tr key={s.id}>
                  <td>{s.employee_name} ({s.employee_code})</td>
                  <td className="nowrap">{fmtDateDMY(s.termination_date)}</td>
                  <td className="nowrap">{s.years_of_service} سنة و{s.months_due} شهر</td>
                  <td className="num">{fmtMoney(s.eos_amount)}</td>
                  <td className="nowrap">{fmtMoney(s.unused_leave_amount)} عن {s.unused_leave_days} يوم</td>
                  <td className="num">{fmtMoney(s.loan_deduction)}</td>
                  <td className="num"><strong>{fmtMoney(s.net_amount)}</strong></td>
                  <td>
                    {labelOfStatus(STATUS, s.status)}
                    {s.journal_entry ? (
                      <div>
                        <JournalInlineLink onClick={() => setJournalFor(s.journal_entry ?? null)} />
                      </div>
                    ) : null}
                  </td>
                  <td>
                    {s.status === "draft" && canPost && (
                      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => { if (window.confirm("ترحيل التسوية ينهي خدمة الموظف ويصفّي سلفه ويرحّل القيد. متابعة؟")) void run(() => apiPost(`/hr/eos-settlements/${s.id}/post/`, {})); }}>
                        ترحيل
                      </Button>
                    )}{" "}
                    {s.status === "draft" && canEdit && (
                      // رسالة رفض الترحيل تقول «أعد احتساب المسودة»، وكان
                      // المسار الوحيد لتغيير أي مدخل هو تعديل بيانات العمل
                      // نفسها. الـendpoint موجود (hr/views.py:4504) والشاشة
                      // ما كانش فيها زرار له.
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        type="button"
                        disabled={busy}
                        title="يعيد بناء لقطات المسودة من الوضع الحالي بلا تغيير أي مدخل"
                        onClick={() => {
                          if (window.confirm("إعادة احتساب المسودة من بيانات العمل الحالية؟ اللقطات القديمة هتُستبدل."))
                            void run(() => apiPost(`/hr/eos-settlements/${s.id}/recalculate/`, {}));
                        }}
                      >
                        إعادة احتساب
                      </Button>
                    )}{" "}
                    {s.status === "posted" && canPost && payFor !== s.id && (
                      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => { setTreasuryAccount(""); setPayFor(s.id); }}>
                        صرف الصافي
                      </Button>
                    )}{" "}
                    {(s.status === "posted" || s.status === "paid") && canReverse && (
                      <Button variant="primary" size="sm" type="button" disabled={busy} onClick={() => { if (window.confirm("عكس آخر مرحلة (الصرف ثم الترحيل)؟")) void run(() => apiPost(`/hr/eos-settlements/${s.id}/reverse/`, {})); }}>
                        عكس
                      </Button>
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
                        <Button variant="primary" type="button" disabled={busy || !treasuryAccount} onClick={() => {
                            const id = payFor;
                            void run(async () => {
                              await apiPost(`/hr/eos-settlements/${id}/pay/`, { treasury_account: Number(treasuryAccount) });
                              setPayFor(null);
                              setTreasuryAccount("");
                            });
                          }}
                        >
                          تأكيد الصرف
                        </Button>
                        <Button variant="outline-secondary" type="button" onClick={() => { setPayFor(null); setTreasuryAccount(""); }}>
                          إلغاء
                        </Button>
                      </div>
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table></div>
        )}
      </Card>
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد تسوية نهاية الخدمة" onClose={() => setJournalFor(null)} />
      )}
        </>
      )}
    </div>
  );
}
