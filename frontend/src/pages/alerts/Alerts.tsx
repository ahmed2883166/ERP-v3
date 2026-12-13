// مركز التنبيهات — تنبيهات محسوبة عند القراءة من البيانات الموجودة
// (بلا مهام خلفية ولا بريد): مستحقات، عهد، شيكات، التزامات مرتبات،
// إقرارات ضريبية، تأمين أصول، حد ائتمان. كل تنبيه يربط بصفحته.
//
// شاشتان (معيار الفصل بين القائمة والفورم — docs/ui-table-standard-ar.md):
//   /alerts               القائمة: التنبيهات المفتوحة + فترات الإقرار الضريبي.
//   /alerts/tax-settings  الفورم: دورية الإقرار ويوم استحقاقه.
import { useEffect, useState, type FormEvent } from "react";
import { Link, useMatch } from "react-router-dom";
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
  DataTable,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  useLoad,
} from "../../components/ui";
import { EmptyState } from "../../components/EmptyState";
import { Button } from "../../components/Button";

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

function periodStatus(p: TaxDuePeriod): { tone: "red" | "amber" | "blue"; label: string } {
  if (p.filed) return { tone: "blue", label: "قُدّم" };
  if (p.status === "overdue") return { tone: "red", label: "متأخر" };
  if (p.status === "due_soon") return { tone: "amber", label: "مستحق قريبًا" };
  return { tone: "blue", label: "غير مستحق" };
}

export function AlertsPage() {
  // الشاشتان منفصلتان: القائمة وفورم إعدادات الإقرار الضريبي.
  const isSettings = Boolean(useMatch("/alerts/tax-settings"));
  return isSettings ? <TaxSettingsPage /> : <AlertsListPage />;
}

/** شاشة القائمة: التنبيهات المفتوحة ثم فترات الإقرار الضريبي — بلا أي فورم. */
function AlertsListPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("alerts:manage");
  const [reloadKey, setReloadKey] = useState(0);
  const [taxError, setTaxError] = useState<string | null>(null);
  const [marking, setMarking] = useState<string | null>(null);

  const alerts = useLoad<AlertsResponse>(
    () => apiGet<AlertsResponse>(`/alerts/list/?company=${companyId}`),
    [companyId, reloadKey],
  );
  const duePeriods = useLoad<{ setting: TaxFilingSetting; periods: TaxDuePeriod[] }>(
    () =>
      apiGet<{ setting: TaxFilingSetting; periods: TaxDuePeriod[] }>(
        `/alerts/tax-settings/due-periods/?company=${companyId}`,
      ),
    [companyId, reloadKey],
  );

  // «تم التقديم» إجراء إدارة — لا يُعرض لمن لا يملك alerts:manage.
  const markFiled = async (periodKey: string) => {
    setMarking(periodKey);
    setTaxError(null);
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
        <EmptyState title="لا توجد بيانات." />
      ) : alerts.data.total === 0 ? (
        <Card title="لا تنبيهات مفتوحة">
          <p className="muted">كل الالتزامات مسددة أو غير مستحقة بعد — لا شيء يحتاج انتباهك الآن.</p>
        </Card>
      ) : (
        <Card title="التنبيهات المفتوحة">
          <p className="muted">
            {alerts.data.total} تنبيهًا — عاجل: {alerts.data.counts.danger}، تحذير:{" "}
            {alerts.data.counts.warning}، معلومة: {alerts.data.counts.info}
            {alerts.data.as_of ? ` — حتى ${fmtDateDMY(alerts.data.as_of)}` : ""}
          </p>
          <DataTable
            columns={[
              {
                key: "severity",
                header: "الدرجة",
                render: (item) => (
                  <StatusBadge tone={SEVERITY_TONE[item.severity]}>
                    {SEVERITY_LABEL[item.severity]}
                  </StatusBadge>
                ),
              },
              {
                key: "title",
                header: "التنبيه",
                text: true,
                render: (item) => (
                  <>
                    <strong>{item.title}</strong>
                    <div className="muted small">{item.detail}</div>
                  </>
                ),
              },
              {
                key: "amount",
                header: "المبلغ",
                numeric: true,
                render: (item) => (item.amount != null ? fmtMoney(item.amount) : "—"),
              },
              {
                key: "action",
                header: "إجراء",
                render: (item) => (
                  <Link className="btn btn-sm btn-outline-secondary" to={item.link}>
                    فتح
                  </Link>
                ),
              },
            ]}
            rows={alerts.data.alerts}
            rowKey={(item, i) => `${item.kind}-${i}`}
          />
        </Card>
      )}

      <Card title="التقويم الضريبي — مواعيد تقديم الإقرارات">
        <p className="muted">
          الافتراضي: إقرار شهري مستحق يوم 15 من الشهر التالي. غيّر الدورية أو يوم
          الاستحقاق من إعدادات التقويم الضريبي، وعلّم الفترة "قُدّم" بعد تقديم
          الإقرار فيتوقف تنبيهها.
        </p>
        {canManage && (
          <div className="form-actions">
            <Link className="btn btn-outline-secondary" to="/alerts/tax-settings">
              إعدادات التقويم الضريبي
            </Link>
          </div>
        )}
        <ErrorBox message={taxError} />
        {duePeriods.loading ? (
          <Loading />
        ) : duePeriods.error ? (
          <ErrorBox message={duePeriods.error} />
        ) : (
          <DataTable
            columns={[
              { key: "label", header: "الفترة", render: (p) => p.label_ar },
              { key: "due", header: "الاستحقاق", render: (p) => fmtDateDMY(p.due_date) },
              {
                key: "status",
                header: "الحالة",
                render: (p) => {
                  const st = periodStatus(p);
                  return <StatusBadge tone={st.tone}>{st.label}</StatusBadge>;
                },
              },
              {
                key: "action",
                header: "إجراء",
                render: (p) =>
                  p.filed ? (
                    "—"
                  ) : (
                    <Button
                      size="sm"
                      variant="outline-secondary"
                      disabled={!canManage || marking === p.period_key}
                      onClick={() => void markFiled(p.period_key)}
                    >
                      {marking === p.period_key ? "جارٍ…" : "تم التقديم"}
                    </Button>
                  ),
              },
            ]}
            rows={duePeriods.data?.periods ?? []}
            rowKey={(p) => p.period_key}
            emptyMessage="لا توجد فترات مستحقة قريبًا."
          />
        )}
      </Card>
    </div>
  );
}

/** شاشة الفورم: إعدادات الإقرار الضريبي وحدها. */
function TaxSettingsPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // إعدادات الإقرارات الضريبية تُعدَّل بـalerts:manage في الخادم — لا تُعرض
  // حقول تعديل لمن لا يملكها.
  const { hasPerm } = usePermissions();
  const canManage = hasPerm("alerts:manage");
  const [reloadKey, setReloadKey] = useState(0);

  const taxSettings = useLoad<TaxFilingSetting[]>(
    () => apiGet<TaxFilingSetting[]>(`/alerts/tax-settings/?company=${companyId}`),
    [companyId, reloadKey],
  );

  const [frequency, setFrequency] = useState("monthly");
  const [dueDay, setDueDay] = useState("15");
  const [taxFormSynced, setTaxFormSynced] = useState(false);
  const [taxError, setTaxError] = useState<string | null>(null);
  const [taxMsg, setTaxMsg] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const saveTaxSettings = async (e: FormEvent) => {
    e.preventDefault();
    setTaxError(null);
    setTaxMsg(null);
    const day = Number(dueDay);
    if (!Number.isInteger(day) || day < 1 || day > 28) {
      setTaxError("يوم الاستحقاق يجب أن يكون رقمًا من 1 إلى 28.");
      return;
    }
    setSaving(true);
    try {
      await apiPut<TaxFilingSetting>(
        `/alerts/tax-settings/save/?company=${companyId}`,
        { frequency, due_day: day },
      );
      setTaxMsg("تم حفظ إعدادات الإقرار الضريبي.");
      setReloadKey((k) => k + 1);
    } catch (err) {
      setTaxError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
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
        title="إعدادات التقويم الضريبي"
        subtitle="دورية الإقرار ويوم استحقاقه — منها تُحسب فترات الإقرار وتنبيهاتها"
      />
      <div style={{ marginBottom: "0.75rem" }}>
        <Link className="btn btn-outline-secondary" to="/alerts">
          ← رجوع للتنبيهات
        </Link>
      </div>
      <Card title="بيانات الإقرار">
        {taxSettings.loading ? (
          <Loading />
        ) : taxSettings.error ? (
          <ErrorBox message={taxSettings.error} />
        ) : !canManage ? (
          <p className="muted">إعدادات الإقرارات الضريبية تُعدَّل بصلاحية إدارة التنبيهات (alerts:manage).</p>
        ) : (
          <form className="form-grid" onSubmit={saveTaxSettings}>
            <label className="field">
              <span>دورية الإقرار</span>
              <select value={frequency} onChange={(e) => setFrequency(e.target.value)}>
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
              <Button type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الإعدادات"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/alerts">
                رجوع للتنبيهات
              </Link>
            </div>
          </form>
        )}
        <ErrorBox message={taxError} />
        {taxMsg && <p style={{ color: "var(--success)" }}>{taxMsg}</p>}
      </Card>
    </div>
  );
}
