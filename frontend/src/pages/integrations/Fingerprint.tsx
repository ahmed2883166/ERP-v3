// بصمة الحضور — مرحلة ما قبل الربط: استيراد ملف مع معاينة قبل الحفظ،
import { inputValue, readInput } from "../commercial";
// تجميع دخول/خروج، وتقرير أكواد غير مطابقة. بلا جهاز يبقى الحضور يدويًا.
import { useState } from "react";
import { apiDelete, apiGet, apiPatch, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { fmtDateTimeDMY } from "../../dates";
import { TableEmpty } from "../../components/TableEmpty";

interface Preview {
  total: number;
  valid: number;
  matched: number;
  unmatched_codes: string[];
  errors: { row: number; errors: string[] }[];
  created?: number;
  duplicates?: number;
}

interface DeviceToken {
  id: number;
  label: string;
  serial_number: string;
  branch_name: string;
  prefix: string;
  active: boolean;
  last_used_at: string | null;
}

interface UnmatchedRow {
  id: number;
  device_code: string;
  punched_at: string;
  punch_type: string;
  branch_name: string;
}

interface EmployeeOption {
  id: number;
  code: string;
  full_name_ar: string;
}

interface AttendanceSettings {
  shift_start: string;
  shift_end: string;
  grace_minutes: number;
  early_grace_minutes: number;
}

export function FingerprintPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canEdit = hasPerm("hr:edit");
  const companyId = companyIdOf(user);
  const [csvText, setCsvText] = useState("device_code,punched_at,punch_type\n");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [settingsForm, setSettingsForm] = useState<Partial<AttendanceSettings>>({});
  const [refreshKey, setRefreshKey] = useState(0);
  const [tokenForm, setTokenForm] = useState({ label: "", serial_number: "" });
  const [newToken, setNewToken] = useState("");
  const [picks, setPicks] = useState<Record<number, string>>({});

  const settings = useLoad<AttendanceSettings>(
    async () => apiGet<AttendanceSettings>(`/integrations/attendance-settings/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const unmatched = useLoad<{ unmatched_codes: string[] }>(
    async () => apiGet<{ unmatched_codes: string[] }>(`/integrations/punches/unmatched/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const tokens = useLoad<DeviceToken[] | { results: DeviceToken[] }>(
    async () => apiGet(`/integrations/device-tokens/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const unmatchedRows = useLoad<{ rows: UnmatchedRow[] }>(
    async () => apiGet(`/integrations/punches/unmatched-rows/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const employees = useLoad<EmployeeOption[] | { results: EmployeeOption[] }>(
    async () => apiGet(`/hr/employees/?company=${companyId}`),
    [companyId],
  );
  const tokenList: DeviceToken[] = Array.isArray(tokens.data) ? tokens.data : (tokens.data?.results ?? []);
  const employeeList: EmployeeOption[] = Array.isArray(employees.data) ? employees.data : (employees.data?.results ?? []);
  const current = settings.data ? { ...settings.data, ...settingsForm } : undefined;

  const createToken = async () => {
    setError(null);
    if (!tokenForm.label.trim()) {
      setError("اكتب اسم الجهاز أولًا.");
      return;
    }
    try {
      const data = await apiPost<DeviceToken & { token: string }>(
        `/integrations/device-tokens/?company=${companyId}`,
        tokenForm,
      );
      setNewToken(data.token);
      setTokenForm({ label: "", serial_number: "" });
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إنشاء التوكن");
    }
  };

  const revokeToken = async (id: number) => {
    if (!window.confirm("إلغاء توكن الجهاز؟ البصمات القديمة تبقى، والجهاز لن يستطيع الإرسال بعدها.")) return;
    setError(null);
    try {
      await apiDelete(`/integrations/device-tokens/${id}/?company=${companyId}`);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الإلغاء");
    }
  };

  const matchPunch = async (row: UnmatchedRow) => {
    const employee = picks[row.id];
    if (!employee) {
      setError("اختر الموظف أولًا.");
      return;
    }
    setError(null);
    try {
      await apiPost(`/integrations/punches/${row.id}/match/?company=${companyId}`, { employee: Number(employee) });
      setPicks((prev) => ({ ...prev, [row.id]: "" }));
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الربط");
    }
  };

  const run = async (path: string) => {
    setError(null);
    try {
      const data = await apiPost<Preview>(path, { csv_text: csvText });
      setPreview(data);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر التنفيذ");
    }
  };

  const saveSettings = async () => {
    setError(null);
    try {
      await apiPatch(`/integrations/attendance-settings/?company=${companyId}`, settingsForm);
      setSettingsForm({});
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    }
  };

  if (settings.loading) return <Loading />;
  return (
    <>
      <PageHeader title="بصمة الحضور" subtitle="استيراد بصمات بمعاينة قبل الحفظ — بلا جهاز يبقى الحضور اليدوي كما هو" />
      <ErrorBox message={error ?? settings.error} />
      <Card title="قواعد الوردية">
        {current && (
          <div className="row g-3 align-items-end">
            <div className="col-md-3">
              <label className="form-label">بداية الوردية</label>
              <input className="form-control" type="time" value={current.shift_start.slice(0, 5)} disabled={!canEdit}
                onChange={(e) => setSettingsForm({ ...settingsForm, shift_start: e.target.value })} />
            </div>
            <div className="col-md-3">
              <label className="form-label">نهاية الوردية</label>
              <input className="form-control" type="time" value={current.shift_end.slice(0, 5)} disabled={!canEdit}
                onChange={(e) => setSettingsForm({ ...settingsForm, shift_end: e.target.value })} />
            </div>
            <div className="col-md-3">
              <label className="form-label">سماح التأخير (دقائق)</label>
              <input className="form-control" inputMode="numeric" value={inputValue(current.grace_minutes)} disabled={!canEdit}
                onChange={(e) => setSettingsForm({ ...settingsForm, grace_minutes: readInput(e.target.value) })} />
            </div>
            {canEdit && (
              <div className="col-md-3">
                <button type="button" className="btn btn-primary" onClick={() => void saveSettings()}>حفظ القواعد</button>
              </div>
            )}
          </div>
        )}
        <p className="muted mt-2">اربط كل موظف بكود جهازه من ملف الموظف (حقل «كود جهاز البصمة»).</p>
      </Card>
      <Card title="استيراد بصمات (CSV)">
        <textarea className="form-control" dir="ltr" rows={8} value={csvText} onChange={(e) => setCsvText(e.target.value)} />
        {canEdit && (
          <div className="mt-3">
            <button type="button" className="btn btn-outline-primary me-2" onClick={() => void run("/integrations/punches/preview/")}>معاينة</button>
            <button type="button" className="btn btn-primary" onClick={() => void run("/integrations/punches/commit/")}>حفظ وتجميع الحضور</button>
          </div>
        )}
        {preview && (
          <div className="mt-3">
            <p>
              الصفوف: {preview.total} — الصالحة: {preview.valid} — المطابقة لموظفين: {preview.matched}
              {preview.created != null && <> — حُفظت: {preview.created} — مكررة: {preview.duplicates}</>}
            </p>
            {preview.unmatched_codes.length > 0 && (
              <div className="alert alert-warning">أكواد غير مطابقة لموظف: {preview.unmatched_codes.join("، ")}</div>
            )}
            {preview.errors.map((e) => (
              <div className="alert alert-danger" key={e.row}>صف {e.row}: {e.errors.join("؛ ")}</div>
            ))}
          </div>
        )}
      </Card>
      <Card title="أجهزة البصمة — توكن لكل شركة">
        <p className="muted">
          كل جهاز له توكن خاص بشركتك، وهو المصادقة الوحيدة للجهاز. انسخ أحد المسارين إلى إعدادات الجهاز:
        </p>
        <pre dir="ltr" className="muted" style={{ whiteSpace: "pre-wrap", marginBottom: 12 }}>
{`HTTP:   POST /api/integrations/device/punches/   (Authorization: Bearer <token>)
ZKTeco: GET/POST /api/integrations/iclock/cdata/?SN=<serial>&token=<token>`}
        </pre>
        {canEdit && (
          <div className="row g-2 align-items-end">
            <div className="col-md-4">
              <label className="form-label">اسم الجهاز</label>
              <input className="form-control" value={tokenForm.label}
                onChange={(e) => setTokenForm({ ...tokenForm, label: e.target.value })} />
            </div>
            <div className="col-md-3">
              <label className="form-label">الرقم التسلسلي (اختياري)</label>
              <input className="form-control" dir="ltr" value={tokenForm.serial_number}
                onChange={(e) => setTokenForm({ ...tokenForm, serial_number: e.target.value })} />
            </div>
            <div className="col-md-3">
              <button type="button" className="btn btn-primary" onClick={() => void createToken()}>إنشاء توكن</button>
            </div>
          </div>
        )}
        {newToken && (
          <div className="alert alert-success mt-3">
            <div>التوكن يُعرض مرة واحدة فقط — انسخه الآن إلى الجهاز:</div>
            <code dir="ltr" style={{ wordBreak: "break-all" }}>{newToken}</code>
          </div>
        )}
        {tokenList.length === 0 ? (
          <p className="muted mt-2">لا أجهزة مسجلة بعد.</p>
        ) : (
          <div className="table-wrap mt-2"><table className="table">
            <thead><tr><th>الجهاز</th><th>الرقم التسلسلي</th><th>الفرع</th><th>بداية التوكن</th><th>آخر استخدام</th><th>الحالة</th><th>إجراءات</th></tr></thead>
            <tbody>
              {tokenList.length === 0 && (
                <tr>
                  <TableEmpty colSpan={7} text="لا توجد بيانات بعد." />
                </tr>
              )}
              {tokenList.map((token) => (
                <tr key={token.id}>
                  <td>{token.label}</td>
                  <td dir="ltr">{token.serial_number || "—"}</td>
                  <td>{token.branch_name || "كل الفروع"}</td>
                  <td dir="ltr">{token.prefix}…</td>
                  <td className="nowrap">{token.last_used_at ? fmtDateTimeDMY(token.last_used_at) : "—"}</td>
                  <td>{token.active ? "مفعّل" : "ملغى"}</td>
                  <td>
                    {canEdit && token.active && (
                      <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => void revokeToken(token.id)}>إلغاء</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Card>
      <Card title="بصمات غير مطابقة — اربطها بموظف">
        {(unmatchedRows.data?.rows ?? []).length === 0 ? (
          <p className="muted">لا بصمات غير مطابقة — كل البصمات مرتبطة بموظفين.</p>
        ) : (
          <div className="table-wrap"><table className="table">
            <thead><tr><th>كود الجهاز</th><th>الوقت</th><th>النوع</th><th>الفرع</th><th>اربط بموظف</th></tr></thead>
            <tbody>
              {employeeList.length === 0 && (
                <tr>
                  <TableEmpty colSpan={5} text="لا توجد بيانات بعد." />
                </tr>
              )}
              {(unmatchedRows.data?.rows ?? []).map((row) => (
                <tr key={row.id}>
                  <td dir="ltr">{row.device_code}</td>
                  <td className="nowrap">{fmtDateTimeDMY(row.punched_at)}</td>
                  <td>{row.punch_type === "in" ? "دخول" : row.punch_type === "out" ? "خروج" : "غير محدد"}</td>
                  <td>{row.branch_name || "—"}</td>
                  <td>
                    <div className="d-flex gap-2">
                      <select className="form-select form-select-sm" value={picks[row.id] ?? ""} disabled={!canEdit}
                        onChange={(e) => setPicks({ ...picks, [row.id]: e.target.value })}>
                        <option value="">اختر موظفًا…</option>
                        {employeeList.map((employee) => (
                          <option key={employee.id} value={employee.id}>{employee.code} — {employee.full_name_ar}</option>
                        ))}
                      </select>
                      {canEdit && (
                        <button type="button" className="btn btn-sm btn-primary" onClick={() => void matchPunch(row)}>ربط</button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Card>
      <Card title="أكواد غير مطابقة محفوظة">
        {(unmatched.data?.unmatched_codes ?? []).length === 0 ? (
          <p className="muted">لا أكواد غير مطابقة.</p>
        ) : (
          <p>{unmatched.data?.unmatched_codes.join("، ")}</p>
        )}
      </Card>
    </>
  );
}
