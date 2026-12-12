// مركز التنبيهات — تنبيهات محسوبة عند القراءة من البيانات الموجودة
// (بلا مهام خلفية ولا بريد): مستحقات، عهد، شيكات، التزامات مرتبات،
// إقرارات ضريبية، تأمين أصول، حد ائتمان. كل تنبيه يربط بصفحته.
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  apiGet,
  apiPost,
  apiPut,
  companyIdOf,
  fmtMoney,
  type AlertsResponse,
  type TaxDuePeriod,
  type TaxFilingSetting,
} from "../../api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import { fmtDateDMY } from "../../dates";
import {
  Card,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
} from "../../components/ui";

const SEVERITY_TONE = {
  danger: "red",
  warning: "amber",
  info: "blue",
} as const;

const SEVERITY_LABEL = {
  danger: "عاجل",
  warning: "تحذير",
  info: "معلومة",
} as const;

const FREQUENCIES = [
  { value: "monthly", label: "شهري" },
  { value: "quarterly", label: "ربع سنوي" },
  { value: "annual", label: "سنوي" },
];

export function AlertsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // إعدادات الإقرارات الضريبية تُعدَّل بـalerts:manage في الخادم — لا تُعرض
  // حقول تعديل لمن لا يملكها (زر «تم التقديم» نفسه إجراء إدارة).
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("alerts:manage");
  const [reloadKey, setReloadKey] = useState(0);

  const alerts = useLoad<AlertsResponse>(
    () => apiGet<AlertsResponse>(`/alerts/list/?company=${companyId}`),
    [companyId, reloadKey],
  );
  const taxSettings = useLoad<TaxFilingSetting[]>(
    () => apiGet<TaxFilingSetting[]>(`/alerts/tax-settings/?company=${companyId}`),
    [companyId, reloadKey],
  );
  const duePeriods = useLoad<{ setting: TaxFilingSetting; periods: TaxDuePeriod[] }>(
    () =>
      apiGet<{ setting: TaxFilingSetting; periods: TaxDuePeriod[] }>(
        `/alerts/tax-settings/due-periods/?company=${companyId}`,
      ),
    [companyId, reloadKey],
  );

  const [frequency, setFrequency] = useState("monthly");
  const [dueDay, setDueDay] = useState("15");
  const [taxFormSynced, setTaxFormSynced] = useState(false);
  const [taxError, setTaxError] = useState<string | null>(null);
  const [taxMsg, setTaxMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [marking, setMarking] = useState<string | null>(null);

  const saveTaxSettings = async (e: FormEvent) => {
    e.preventDefault();
    setTaxError(null);
    setTaxMsg(null);
    setSaving(true);
    try {
      await apiPut<TaxFilingSetting>(
        `/alerts/tax-settings/save/?company=${companyId}`,
        { frequency, due_day: Number(dueDay) },
      );
      setTaxMsg("تم حفظ إعدادات الإقرار الضريبي.");
      setReloadKey((k) => k + 1);
    } catch (err) {
      setTaxError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  const markFiled = async (periodKey: string) => {
    setMarking(periodKey);
    try {
      await apiPost(`/alerts/tax-settings/mark-filed/?company=${companyId}`, {
        period_key: periodKey,
      });
      setReloadKey((k) => k + 1);
    } catch (err) {
      setTaxError(err instanceof Error ? err.message : "تعذّر التسجيل");
    } finally {
      setMarking(null);
    }
  };

  const setting = (taxSettings.data ?? [])[0];

  // مزامنة النموذج مع إعداد الشركة المحفوظ عند أول تحميل (بعدها الحالة
  // المحلية هي مصدر العرض حتى يحفظ المستخدم).
  useEffect(() => {
    if (setting && !taxFormSynced) {
      setFrequency(setting.frequency);
      setDueDay(String(setting.due_day));
      setTaxFormSynced(true);
    }
  }, [setting, taxFormSynced]);

  return (
    <div>
      <PageHeader
        title="مركز التنبيهات"
        subtitle="التزامات الشركة المستحقة والقريبة — تُحسب من بياناتك عند كل فتح، بلا مهام خلفية"
      />
      {alerts.loading ? (
        <Loading />
      ) : alerts.error ? (
        <ErrorBox message={alerts.error} />
      ) : !alerts.data ? (
        <p className="muted">لا توجد بيانات.</p>
      ) : alerts.data.total === 0 ? (
        <Card title="لا تنبيهات مفتوحة">
          <p className="muted">كل الالتزامات مسددة أو غير مستحقة بعد — لا شيء يحتاج انتباهك الآن.</p>
        </Card>
      ) : (
        <>
          <p className="muted">
            {alerts.data.total} تنبيهًا — عاجل: {alerts.data.counts.danger}، تحذير:{" "}
            {alerts.data.counts.warning}، معلومة: {alerts.data.counts.info}
          </p>
          <Card title="التنبيهات المفتوحة">
            <div className="table-wrap">
              <table className="table">
                <tbody>
                  {alerts.data.alerts.map((item, i) => (
                    <tr key={`${item.kind}-${i}`}>
                      <td>
                        <StatusBadge tone={SEVERITY_TONE[item.severity]}>
                          {SEVERITY_LABEL[item.severity]}
                        </StatusBadge>
                      </td>
                      <td>
                        <strong>{item.title}</strong>
                        <div className="muted small">{item.detail}</div>
                      </td>
                      <td>{item.amount != null ? fmtMoney(item.amount) : "—"}</td>
                      <td>
                        <Link className="btn btn-sm btn-outline-secondary" to={item.link}>
                          فتح
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      <Card title="التقويم الضريبي — مواعيد تقديم الإقرارات">
        <p className="muted">
          الافتراضي: إقرار شهري مستحق يوم 15 من الشهر التالي. غيّر الدورية أو يوم
          الاستحقاق، وعلّم الفترة "قُدّم" بعد تقديم الإقرار فيتوقف تنبيهها.
        </p>
        {taxSettings.loading ? (
          <Loading />
        ) : !canManage ? (
          <p className="muted">إعدادات الإقرارات الضريبية تُعدَّل بصلاحية إدارة التنبيهات (alerts:manage).</p>
        ) : (
          <form className="form-grid" onSubmit={saveTaxSettings}>
            <label className="field">
              <span>دورية الإقرار</span>
              <select
                value={frequency}
                onChange={(e) => setFrequency(e.target.value)}
              >
                {FREQUENCIES.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>يوم الاستحقاق من الشهر (1–28)</span>
              <input
                type="number"
                min={1}
                max={28}
                value={dueDay}
                onChange={(e) => setDueDay(e.target.value)}
              />
            </label>
            <div className="form-actions">
              <button className="btn btn-primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الإعدادات"}
              </button>
            </div>
          </form>
        )}
        <ErrorBox message={taxError} />
        {taxMsg && <p style={{ color: "var(--success)" }}>{taxMsg}</p>}
        {duePeriods.loading ? (
          <Loading />
        ) : duePeriods.error ? (
          <ErrorBox message={duePeriods.error} />
        ) : duePeriods.data && duePeriods.data.periods.length > 0 ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>الفترة</th>
                  <th>الاستحقاق</th>
                  <th>الحالة</th>
                  <th>إجراء</th>
                </tr>
              </thead>
              <tbody>
                {duePeriods.data.periods.map((p) => (
                  <tr key={p.period_key}>
                    <td>{p.label_ar}</td>
                    <td>{fmtDateDMY(p.due_date)}</td>
                    <td>
                      <StatusBadge tone={p.status === "overdue" ? "red" : p.status === "due_soon" ? "amber" : "blue"}>
                        {p.filed ? "قُدّم" : p.status === "overdue" ? "متأخر" : p.status === "due_soon" ? "مستحق قريبًا" : "غير مستحق"}
                      </StatusBadge>
                    </td>
                    <td>
                      {!p.filed && (
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-secondary"
                          disabled={!canManage || marking === p.period_key}
                          onClick={() => void markFiled(p.period_key)}
                        >
                          {marking === p.period_key ? "جارٍ…" : "تم التقديم"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">لا توجد فترات مستحقة قريبًا.</p>
        )}
      </Card>
    </div>
  );
}
