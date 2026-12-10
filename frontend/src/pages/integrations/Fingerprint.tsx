// بصمة الحضور — مرحلة ما قبل الربط: استيراد ملف مع معاينة قبل الحفظ،
import { inputValue, readInput } from "../commercial";
// تجميع دخول/خروج، وتقرير أكواد غير مطابقة. بلا جهاز يبقى الحضور يدويًا.
import { useState } from "react";
import { apiGet, apiPatch, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";

interface Preview {
  total: number;
  valid: number;
  matched: number;
  unmatched_codes: string[];
  errors: { row: number; errors: string[] }[];
  created?: number;
  duplicates?: number;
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

  const settings = useLoad<AttendanceSettings>(
    async () => apiGet<AttendanceSettings>(`/integrations/attendance-settings/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const unmatched = useLoad<{ unmatched_codes: string[] }>(
    async () => apiGet<{ unmatched_codes: string[] }>(`/integrations/punches/unmatched/?company=${companyId}`),
    [companyId, refreshKey],
  );
  const current = settings.data ? { ...settings.data, ...settingsForm } : undefined;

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
              <input className="form-control" inputMode="numeric" value={inputValue(settingsForm.grace_minutes)} disabled={!canEdit}
                onChange={(e) => setSettingsForm({ ...settingsForm, grace_minutes: readInput(e.target.value) })} />
            </div>
            {canEdit && (
              <div className="col-md-3">
                <button className="btn btn-primary" onClick={() => void saveSettings()}>حفظ القواعد</button>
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
            <button className="btn btn-outline-primary me-2" onClick={() => void run("/integrations/punches/preview/")}>معاينة</button>
            <button className="btn btn-primary" onClick={() => void run("/integrations/punches/commit/")}>حفظ وتجميع الحضور</button>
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
