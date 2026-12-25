// جاهزية الفاتورة الإلكترونية (ETA / ZATCA) — ربط اختياري بالكامل:
// تعطيله لا يمنع إصدار أو ترحيل أي فاتورة، والمعاينة تعمل دائمًا.
import { useState, type FormEvent } from "react";
import { apiGet, apiPatch, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../../components/ui";

interface Settings {
  authority: string;
  enabled: boolean;
  environment: string;
  tax_registration_number: string;
  client_id: string;
  has_client_secret: boolean;
  has_certificate: boolean;
  api_base_url: string;
  device_id: string;
  ready_to_submit: boolean;
  // حالة الإعداد كما يراها المستخدم: خطوات مسمّاة وما أُنجز منها فعلًا.
  setup_state: string;
  setup_state_display: string;
  setup_steps: { key: string; label: string; done: boolean }[];
  csid_compliance_issued_at: string | null;
  csid_production_issued_at: string | null;
  compliance_check_status: string;
  compliance_checked_at: string | null;
  compliance_check_detail: { status?: string; errors?: { code: string; message: string }[]; warnings?: { code: string; message: string }[]; invoice?: string };
}

interface RecordRow {
  id: number;
  invoice_number: string;
  authority: string;
  status: string;
  status_display: string;
  authority_reference: string;
  authority_status: string;
  last_error: string;
}

const STATUS_TONE: Record<string, "grey" | "amber" | "green" | "red"> = {
  not_submitted: "grey",
  pending: "amber",
  accepted: "green",
  rejected: "red",
};

export function EInvoicePage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("tax:manage");
  // إعدادات الربط للشركة كلها (الخادم يرفض تعديلها بلا نطاق كل الفروع)،
  // أما إدخال الفاتورة لصندوق الصادر فبصلاحية tax:manage وحدها.
  const canEditSettings = canManage && hasPerm("core:branch_all");
  const companyId = companyIdOf(user);
  const [form, setForm] = useState<Partial<Settings> & { client_secret?: string; certificate?: string }>({});
  const [invoiceId, setInvoiceId] = useState("");
  const [otp, setOtp] = useState("");
  const [csidBusy, setCsidBusy] = useState(false);
  const [payload, setPayload] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);
  // قايمة «المرفوضة»: رفض الهيئة يُخزَّن مع الفاتورة وسببه، وتُصلح ثم تُعاد.
  const [onlyRejected, setOnlyRejected] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [checkBusy, setCheckBusy] = useState(false);
  const [checkResult, setCheckResult] = useState<{ passed: boolean; errors: { code: string; message: string }[]; warnings: { code: string; message: string }[] } | null>(null);

  const settings = useLoad<Settings>(async () => apiGet<Settings>(`/integrations/settings/?company=${companyId}`), [companyId, refreshKey]);
  const records = useLoad<RecordRow[]>(
    async () =>
      apiGet<RecordRow[]>(
        `/integrations/einvoice-records/?company=${companyId}${onlyRejected ? "&status=rejected" : ""}`,
      ),
    [companyId, refreshKey, onlyRejected],
  );
  const current: Settings | undefined = settings.data ? { ...settings.data, ...form } : undefined;

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await apiPatch(`/integrations/settings/?company=${companyId}`, form);
      setForm({});
      setNotice("حُفظت إعدادات الربط.");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    }
  };

  // تسجيل CSID عند ZATCA: الامتثال أولًا، وبعد نجاحه يُطلب الإنتاج.
  const registerCsid = async (compliance: boolean) => {
    if (!otp.trim()) {
      setError("أدخل رمز التحقق (OTP) من بوابة فاتورة أولًا.");
      return;
    }
    if (
      !window.confirm(
        compliance
          ? "طلب شهادة امتثال (CSID) من ZATCA؟ يُستخدم الـOTP مرة واحدة، وتُحفظ الشهادة مشفّرة."
          : "طلب شهادة الإنتاج (CSID) من ZATCA؟ تُستخدم شهادة الامتثال المحفوظة للمصادقة.",
      )
    )
      return;
    setError(null);
    setCsidBusy(true);
    try {
      const data = await apiPost<{ request_id: string; ready_to_submit: boolean }>(
        `/integrations/settings/register-csid/?company=${companyId}`,
        { otp: otp.trim(), compliance },
      );
      setOtp("");
      setNotice(
        `تم تسجيل الشهادة (${compliance ? "امتثال" : "إنتاج"})${data.request_id ? ` — رقم الطلب ${data.request_id}` : ""}.`,
      );
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تسجيل الشهادة");
    } finally {
      setCsidBusy(false);
    }
  };

  // اختبار الاتصال: طلب توكن فقط — يثبت صحة معرّف العميل والسر والمضيف.
  const testConnection = async () => {
    setError(null);
    setNotice("");
    setCsidBusy(true);
    try {
      const data = await apiPost<{ ok: boolean; detail: string }>(
        `/integrations/settings/test-connection/?company=${companyId}`,
        {},
      );
      setNotice(data.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر اختبار الاتصال");
    } finally {
      setCsidBusy(false);
    }
  };

  // فحص الامتثال: يُرسل عيّنة فاتورة حقيقية إلى ZATCA في بيئة الاختبار.
  // لا «تم» بغير PASS من الجهة، والتحذيرات تُعرض كما هي.
  const runCompliance = async () => {
    if (!window.confirm("إرسال عيّنة فاتورة إلى ZATCA لفحص الامتثال؟ هذا نداء فعلي على بيئة الاختبار.")) return;
    setError(null);
    setCheckResult(null);
    setCheckBusy(true);
    try {
      const data = await apiPost<{ passed: boolean; errors: { code: string; message: string }[]; warnings: { code: string; message: string }[] }>(
        `/integrations/settings/compliance-check/?company=${companyId}`,
        {},
      );
      setCheckResult(data);
      setNotice(data.passed ? "اجتازت العيّنة فحص الامتثال." : "لم تجتز العيّنة فحص الامتثال — راجع الرسائل.");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر فحص الامتثال");
    } finally {
      setCheckBusy(false);
    }
  };

  // تحديث الحالة: يقرأ الحالة النهائية من الجهة، ولا يفترض نجاحًا.
  const refreshStatus = async (row: RecordRow) => {
    setError(null);
    setNotice("");
    setBusyId(row.id);
    try {
      const data = await apiPost<{ record: RecordRow; submission: { authority_status: string } }>(
        `/integrations/einvoice-records/${row.id}/refresh-status/`,
        {},
      );
      setNotice(
        `الفاتورة ${row.invoice_number}: حالة الجهة ${data.record.authority_status || "غير معروفة"} — ${data.record.status_display}.`,
      );
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحديث الحالة");
    } finally {
      setBusyId(null);
    }
  };

  const preview = async () => {
    setError(null);
    try {
      const data = await apiPost<{ payload: string }>("/integrations/einvoice-records/preview/", {
        sales_invoice: Number(invoiceId),
      });
      setPayload(data.payload);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّرت المعاينة");
    }
  };

  const queue = async () => {
    if (
      !window.confirm(
        "إضافة الفاتورة إلى صندوق الصادر تُنشئ طلب إرسال جاهزًا لدى الهيئة الضريبية" +
          " (لا يُرسل الآن — الإرسال خطوة منفصلة من شاشة الصندوق). متابعة؟",
      )
    )
      return;
    setError(null);
    try {
      await apiPost("/integrations/einvoice-records/queue/", { sales_invoice: Number(invoiceId) });
      setNotice("أُضيفت الفاتورة لصندوق الصادر.");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّرت الإضافة لصندوق الصادر");
    }
  };

  // إعادة إرسال فاتورة مرفوضة: الخادم يبني حمولة جديدة من بيانات الفاتورة
  // الحالية (الحمولة القديمة تخصّ الفاتورة قبل الإصلاح)، فيُنتج طلبًا جديدًا
  // في صندوق الصادر — الإرسال الفعلي خطوة منفصلة.
  const resubmit = async (row: RecordRow) => {
    if (
      !window.confirm(
        `إعادة إرسال الفاتورة ${row.invoice_number} بعد إصلاحها؟\n` +
          "تُبنى الحمولة من بيانات الفاتورة الحالية ويُضاف طلب إرسال جديد للصندوق.",
      )
    )
      return;
    setError(null);
    setNotice("");
    setBusyId(row.id);
    try {
      await apiPost(`/integrations/einvoice-records/${row.id}/resubmit/`, {});
      setNotice(`أُضيفت الفاتورة ${row.invoice_number} لصندوق الصادر من جديد.`);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّرت إعادة الإرسال");
    } finally {
      setBusyId(null);
    }
  };

  if (settings.loading) return <Loading />;
  return (
    <>
      <PageHeader title="الفاتورة الإلكترونية" subtitle="جاهزية ربط مصر (ETA) والسعودية (ZATCA) — اختياري، وغيابه لا يعطّل الفوترة" />
      <ErrorBox message={error ?? settings.error} />
      {notice && <div className="alert alert-success">{notice}</div>}
      {current && current.authority !== "none" && (
        <Card title="حالة الإعداد">
          <p>
            <StatusBadge tone={current.setup_state === "ready" ? "green" : current.setup_state === "incomplete" ? "amber" : "grey"}>
              {current.setup_state_display}
            </StatusBadge>
          </p>
          <ol className="mb-2">
            {(current.setup_steps ?? []).map((step) => (
              <li key={step.key}>
                {step.done ? "✔" : "•"} {step.label}
              </li>
            ))}
          </ol>
          <p className="muted">
            «جاهز للإرسال» تعني أن الاعتماد المطلوب محفوظ وخطوات الجهة الإلزامية أُكملت — لا أن فاتورة أُرسلت بنجاح.
          </p>
          {current.authority === "eta" && canEditSettings && (
            <button type="button" className="btn btn-outline-secondary btn-sm" disabled={csidBusy}
              onClick={() => void testConnection()}>اختبار الاتصال بمصلحة الضرائب</button>
          )}
          {current.authority === "zatca" && current.compliance_check_detail?.errors?.length ? (
            <div className="alert alert-danger mt-2">
              <strong>أخطاء آخر فحص امتثال:</strong>
              <ul className="mb-0">
                {current.compliance_check_detail.errors.map((item, index) => (
                  <li key={index}>{item.code ? `${item.code}: ` : ""}{item.message}</li>
                ))}
              </ul>
            </div>
          ) : null}
        </Card>
      )}
      <Card title="إعدادات الربط">
        {current && (
          <form onSubmit={save}>
            <div className="row g-3">
              <div className="col-md-4">
                <label className="form-label">جهة الربط</label>
                <select className="form-select" value={current.authority} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, authority: e.target.value })}>
                  <option value="none">بدون ربط</option>
                  <option value="eta">مصر — ETA</option>
                  <option value="zatca">السعودية — ZATCA</option>
                </select>
              </div>
              <div className="col-md-4">
                <label className="form-label">البيئة</label>
                <select className="form-select" value={current.environment} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, environment: e.target.value })}>
                  <option value="sandbox">بيئة اختبار</option>
                  <option value="production">بيئة حقيقية</option>
                </select>
              </div>
              <div className="col-md-4 form-check align-self-end">
                <input className="form-check-input" type="checkbox" checked={current.enabled} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, enabled: e.target.checked })} id="einvoice-enabled" />
                <label className="form-check-label" htmlFor="einvoice-enabled">الربط مفعّل</label>
              </div>
              <div className="col-md-4">
                <label className="form-label">رقم التسجيل الضريبي</label>
                <input className="form-control" value={current.tax_registration_number} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, tax_registration_number: e.target.value })} />
              </div>
              <div className="col-md-4">
                <label className="form-label">معرّف العميل (Client ID)</label>
                <input className="form-control" value={current.client_id} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, client_id: e.target.value })} />
              </div>
              <div className="col-md-4">
                <label className="form-label">سر العميل {current.has_client_secret ? "(محفوظ — اتركه فارغًا للإبقاء)" : ""}</label>
                <input className="form-control" type="password" value={form.client_secret ?? ""} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, client_secret: e.target.value })} />
              </div>
              <div className="col-md-6">
                <label className="form-label">الشهادة الرقمية {current.has_certificate ? "(محفوظة — اتركها فارغة للإبقاء)" : ""}</label>
                <textarea className="form-control" rows={2} value={form.certificate ?? ""} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, certificate: e.target.value })} />
              </div>
              <div className="col-md-6">
                <label className="form-label">معرّف الجهاز (ZATCA)</label>
                <input className="form-control" value={current.device_id} disabled={!canEditSettings}
                  onChange={(e) => setForm({ ...form, device_id: e.target.value })} />
              </div>
            </div>
            {canEditSettings && <button className="btn btn-primary mt-3" type="submit">حفظ الإعدادات</button>}
            <p className="muted mt-2">
              {current.ready_to_submit
                ? "الربط مهيأ للإرسال عند توفر شهادة التوقيع من الجهة."
                : "الربط غير مفعّل أو بيانات الاعتماد ناقصة — الفواتير تصدر وتترحل طبيعيًا بدون إرسال رسمي."}
            </p>
          </form>
        )}
      </Card>
      {current?.authority === "zatca" && (
        <Card title="تسجيل شهادة الربط (CSID) — ZATCA">
          <p className="muted">
            رمز التحقق (OTP) يُصدر من بوابة فاتورة ويُستخدم مرة واحدة. المفتاح الخاص لازم يكون محفوظًا
            أولًا لأن طلب الشهادة (CSR) يُولَّد منه. الشهادة والسرّ يُحفظان مشفّرين ولا يُعادان في أي رد.
          </p>
          <div className="row g-2 align-items-end">
            <div className="col-md-4">
              <label className="form-label">رمز التحقق (OTP)</label>
              <input className="form-control" value={otp} disabled={!canEditSettings || csidBusy}
                onChange={(e) => setOtp(e.target.value)} />
            </div>
            <div className="col-md-8">
              <button type="button" className="btn btn-outline-primary me-2" disabled={!canEditSettings || csidBusy}
                onClick={() => void registerCsid(true)}>تسجيل شهادة الامتثال</button>
              <button type="button" className="btn btn-outline-secondary" disabled={!canEditSettings || csidBusy}
                onClick={() => void registerCsid(false)}>تسجيل شهادة الإنتاج</button>
              <button type="button" className="btn btn-outline-primary ms-2" disabled={!canEditSettings || checkBusy}
                onClick={() => void runCompliance()}>{checkBusy ? "جارٍ الفحص..." : "فحص امتثال بعيّنة فاتورة"}</button>
            </div>
          </div>
          {checkResult && (
            <div className={`alert mt-3 ${checkResult.passed ? "alert-success" : "alert-danger"}`}>
              {checkResult.passed ? "اجتازت العيّنة الفحص." : "لم تجتز العيّنة الفحص."}
              {checkResult.errors.length > 0 && (
                <ul className="mb-0">{checkResult.errors.map((item, index) => <li key={index}>{item.code ? `${item.code}: ` : ""}{item.message}</li>)}</ul>
              )}
              {checkResult.warnings.length > 0 && (
                <ul className="mb-0 text-warning">{checkResult.warnings.map((item, index) => <li key={index}>{item.message}</li>)}</ul>
              )}
            </div>
          )}
        </Card>
      )}
      <Card title="معاينة الحمولة الرسمية / صندوق الصادر">
        <div className="row g-2 align-items-end">
          <div className="col-md-4">
            <label className="form-label">رقم فاتورة البيع (المعرّف)</label>
            <input className="form-control" inputMode="numeric" value={invoiceId} onChange={(e) => setInvoiceId(e.target.value)} />
          </div>
          <div className="col-md-8">
            <button type="button" className="btn btn-outline-primary me-2" onClick={() => void preview()} disabled={!invoiceId}>معاينة الحمولة</button>
            {canManage && <button type="button" className="btn btn-outline-secondary" onClick={() => void queue()} disabled={!invoiceId}>إضافة لصندوق الصادر</button>}
          </div>
        </div>
        {payload && <pre dir="ltr" style={{ maxHeight: 320, overflow: "auto", textAlign: "left" }}>{payload}</pre>}
      </Card>
      <Card title="سجلات الإرسال">
        <button type="button" className={`btn btn-sm mb-2 align-self-start ${onlyRejected ? "btn-primary" : "btn-outline-secondary"}`}
          onClick={() => setOnlyRejected((value) => !value)}>
          {onlyRejected ? "عرض كل السجلات" : "عرض المرفوضة فقط"}
        </button>
        {(records.data ?? []).length === 0 ? (
          <p className="muted">
            {onlyRejected ? "لا فواتير مرفوضة — كل الإرسالات مقبولة أو لم تُرسل بعد." : "لا سجلات بعد — تظهر عند معاينة أو إرسال فاتورة."}
          </p>
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>الفاتورة</th><th>الجهة</th><th>الحالة</th><th>حالة الجهة</th><th>مرجع الجهة</th><th>سبب الرفض / آخر خطأ</th><th></th></tr></thead>
            <tbody>
              {(records.data ?? []).map((r) => (
                <tr key={r.id}>
                  <td>{r.invoice_number}</td><td>{(r.authority ?? "").toUpperCase()}</td>
                  <td><StatusBadge tone={STATUS_TONE[r.status] ?? "grey"}>{r.status_display}</StatusBadge></td>
                  <td>{r.authority_status || "—"}</td>
                  <td>{r.authority_reference || "—"}</td><td>{r.last_error || "—"}</td>
                  <td>
                    {canManage && r.status !== "not_submitted" && (
                      <button type="button" className="btn btn-sm btn-outline-secondary me-2" disabled={busyId === r.id}
                        onClick={() => void refreshStatus(r)}>
                        {busyId === r.id ? "جارٍ..." : "تحديث الحالة"}
                      </button>
                    )}
                    {canManage && r.status === "rejected" && (
                      <button type="button" className="btn btn-sm btn-outline-primary" disabled={busyId === r.id}
                        onClick={() => void resubmit(r)}>
                        {busyId === r.id ? "جارٍ..." : "أعد الإرسال"}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Card>
    </>
  );
}
