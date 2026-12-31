import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import {
  apiDelete,
  apiDownload,
  apiDownloadServerNamed,
  apiGet,
  apiGetPage,
  apiPatch,
  apiPost,
  apiPut,
  apiUploadFormProgress,
  companyIdOf,
  type AutoBackupInfo,
  type BackupRun,
  type BackupPackageSummary,
  type BackupSchedule,
  type BackupStatus,
  type ResetRequestData,
  type ResetSummary,
  type TransferProgress,
} from "../../api";
import { useAuth } from "../../auth";
import { Link } from "react-router-dom";
import BackupExternalSettings from "./ExternalSettings";
import { readBackupHealth } from "./health";
import { usePermissions } from "../../permissions";
import {
  Card,
  ErrorBox,
  Loading,
  Notice,
  PageHeader,
  StatusBadge,
  useLoad,
} from "../../components/ui";

import { fmtDateTimeDMY } from "../../dates";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { TimeInput } from "../../components/TimeInput";

export function fmtSize(bytes: number | null | undefined): string {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} بايت`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} ك.ب`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} م.ب`;
  // نسخة قاعدة بيانات كاملة تتجاوز الجيجابايت سريعًا، وكانت تُعرض
  // «٣٤٥٦.٧ م.ب» — رقم لا يُقرأ. الجيجابايت فوق ذلك.
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} ج.ب`;
}

/** رمز تأكيد الاستعادة: يعود من خطوة رفع الملف ولا يبدّل شيئًا بعد. */
type RestoreTicket = {
  token: string;
  filename: string;
  size: number;
  database: string;
  confirmation: string;
  expires_in_minutes: number;
  /** بيان الحزمة قبل التأكيد: شركة/تاريخ/إصدار وما ينقصها (بند ٣٩). */
  package?: BackupPackageSummary | null;
};

/**
 * النسخ الاحتياطي والتصفير (إدارة فقط):
 * - تحميل نسخة احتياطية كاملة (pg_dump) + قائمة النسخ التلقائية.
 * - استعادة نسخة من ملف على خطوتين: رفع الملف ورمز تأكيد، ثم كلمة سر
 *   المشرف العام وكتابة اسم قاعدة البيانات — ترفض أي ملف ليس نسخة من البرنامج.
 * - تصفير البرنامج: يطلب نسخة تلقائية أولًا، ثم كلمة سر المدير + كتابة
 *   اسم الشركة — ولا يمسح شيئًا قبل اكتمال التأكيدين.
 */
/** شريط تقدم تنزيل/رفع: نسبة إن عُرف الحجم، وإلا حجم منقول فقط. */
function TransferProgressBar({ progress, label }: { progress: TransferProgress | null; label: string }) {
  if (!progress) return null;
  const pct =
    progress.total && progress.total > 0 ? Math.min(100, Math.round((progress.loaded / progress.total) * 100)) : null;
  return (
    <p className="muted small" role="status">
      {label}: {fmtSize(progress.loaded)}
      {progress.total ? ` من ${fmtSize(progress.total)}` : ""}
      {pct != null ? ` (${pct}٪)` : ""}{" "}
      {pct != null ? <progress value={pct} max={100} aria-label={label} /> : null}
    </p>
  );
}

export default function BackupPage() {
  const { hasPerm, loading: permLoading } = usePermissions();
  const canView = hasPerm("backup:view");
  const canManage = hasPerm("backup:manage");
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const [reloadKey, setReloadKey] = useState(0);

  const status = useLoad<BackupStatus>(
    () => apiGet<BackupStatus>("/backup/status/"),
    [reloadKey],
  );
  const st = status.data;
  // الحالة تأتي الآن في backup_health (والحقول القديمة أُزيلت من رد مدير
  // النسخ الفرعي) — نقرأها مع رجوع آمن فما تنكسر شاشة خادم قديم.
  const health = readBackupHealth(st);
  const secondaryHealth = health.secondary;
  const schedulerHealth = health.scheduler;
  const isSystemAdmin = canManage && Boolean(st?.system_admin);
  // حزمة النسخة: هل تشمل المرفقات والمفاتيح والترخيص؟ النسخة كانت pg_dump
  // وحده، والعميل يفتحها بعد الاستعادة فيجد المستندات مفقودة — التحذير
  // هنا بالنص الذي يرسله الخادم، لا سطر مبهم.
  const pkg = st?.package ?? null;
  // الخادم (BackupDownloadView / AutoBackupDownloadView) يشترط backup:download
  // كمان: مشرف عام بلا الصلاحية كان يرى الأزرار ويأخذ 403.
  const canHandleFullBackup =
    isSystemAdmin &&
    user?.is_superuser === true &&
    hasPerm("backup:download");

  // -- النسخ المجدولة --
  const schedules = useLoad<BackupSchedule[]>(
    () => apiGet<BackupSchedule[]>("/backup/schedules/"),
    [reloadKey],
  );
  // سجل التشغيل مرقّم خادميًا مع فلتر حالة (بند ٤٠): كان يُجلب كله ثم
  // يُعرض أول ٢٠، ففشل أقدم يختفي. الصفحة ٢٠ والعدد الكلي من الخادم.
  const [runsPage, setRunsPage] = useState(1);
  const [runsStatus, setRunsStatus] = useState("");
  const runs = useLoad(
    () =>
      apiGetPage<BackupRun>(
        `/backup/runs/?page=${runsPage}&page_size=20${runsStatus ? `&status=${runsStatus}` : ""}`,
      ),
    [reloadKey, runsPage, runsStatus],
  );
  const runsRows = runs.data?.results ?? [];
  const runsCount = runs.data?.count ?? 0;
  const runsPages = Math.max(1, Math.ceil(runsCount / 20));
  const [schedFreq, setSchedFreq] = useState("daily");
  const [schedWeekday, setSchedWeekday] = useState("0");
  const [schedTime, setSchedTime] = useState("02:00");
  const [schedKeep, setSchedKeep] = useState("7");
  const [schedError, setSchedError] = useState<string | null>(null);
  const [schedBusy, setSchedBusy] = useState(false);
  // تعديل جدول قائم (بند ٤٠): النموذج نفسه يملأ من الجدول ويحفظ بـPATCH
  // بدل إنشاء جدول ثانٍ وحذف الأول يدويًا.
  const [editingScheduleId, setEditingScheduleId] = useState<number | null>(null);

  const saveSchedule = async (e: FormEvent) => {
    e.preventDefault();
    if (!isSystemAdmin) return;
    setSchedError(null);
    setSchedBusy(true);
    try {
      const payload = {
        frequency: schedFreq,
        weekday: schedFreq === "weekly" ? Number(schedWeekday) : null,
        time_of_day: schedTime,
        keep_n: Number(schedKeep) || 7,
      };
      if (editingScheduleId != null) {
        await apiPatch(`/backup/schedules/${editingScheduleId}/`, payload);
        setEditingScheduleId(null);
      } else {
        await apiPost("/backup/schedules/", {
          // الشركة تُرسل مع الطلب: الخادم يشتقها من المستخدم كاحتياط، لكن طلبًا
          // بلا شركة لمستخدم بلا شركة نشطة كان يرد بـ500 بدل رسالة واضحة.
          ...(companyId != null ? { company: companyId } : {}),
          ...payload,
        });
      }
      setReloadKey((k) => k + 1);
    } catch (err) {
      setSchedError(err instanceof Error ? err.message : "تعذّر حفظ الجدول.");
    } finally {
      setSchedBusy(false);
    }
  };

  const toggleSchedule = async (s: BackupSchedule) => {
    if (!isSystemAdmin) return;
    try {
      await apiPatch(`/backup/schedules/${s.id}/`, { is_active: !s.is_active });
      setReloadKey((k) => k + 1);
    } catch (err) {
      setSchedError(err instanceof Error ? err.message : "تعذّر التغيير.");
    }
  };

  const editSchedule = (s: BackupSchedule) => {
    setEditingScheduleId(s.id);
    setSchedFreq(s.frequency);
    setSchedWeekday(String(s.weekday ?? 0));
    setSchedTime(s.time_of_day.slice(0, 5));
    setSchedKeep(String(s.keep_n));
    setSchedError(null);
  };

  const deleteSchedule = async (s: BackupSchedule) => {
    if (!isSystemAdmin) return;
    if (!window.confirm("حذف هذا الجدول؟")) return;
    try {
      await apiDelete(`/backup/schedules/${s.id}/`);
      setReloadKey((k) => k + 1);
    } catch (err) {
      setSchedError(err instanceof Error ? err.message : "تعذّر الحذف.");
    }
  };

  // -- النسخة اليدوية --
  const [dlBusy, setDlBusy] = useState(false);
  const [dlProgress, setDlProgress] = useState<TransferProgress | null>(null);
  const [dlInfo, setDlInfo] = useState<AutoBackupInfo | null>(null);
  const [dlError, setDlError] = useState<string | null>(null);

  // فشل التنزيل (صلاحية/ملف محذوف/شبكة) كان يُبتلع بلا أي رسالة — وأخطرها
  // «حمّل النسخة قبل التصفير».
  const downloadFile = async (url: string, filename: string) => {
    setDlError(null);
    setDlProgress(null);
    try {
      await apiDownload(url, filename, { onProgress: setDlProgress });
    } catch (e) {
      setDlError(e instanceof Error ? e.message : "تعذّر تنزيل الملف");
    }
  };

  const downloadBackup = async () => {
    if (!canHandleFullBackup) return;
    setDlBusy(true);
    setDlError(null);
    setDlProgress(null);
    try {
      const info = await apiDownloadServerNamed("/backup/download/", { onProgress: setDlProgress });
      setDlInfo({
        filename: info.filename,
        size: info.size,
        created_at: new Date().toISOString(),
        download_url: "",
      });
    } catch (e) {
      setDlError(e instanceof Error ? e.message : "تعذّر تحميل النسخة.");
    } finally {
      setDlBusy(false);
    }
  };

  // -- وجهة النسخة الثانية --
  const [secondaryDir, setSecondaryDir] = useState<string | null>(null);
  const [secondaryMsg, setSecondaryMsg] = useState<string | null>(null);
  const [secondaryError, setSecondaryError] = useState<string | null>(null);
  const [secondaryBusy, setSecondaryBusy] = useState(false);

  const saveSecondary = async (e: FormEvent) => {
    e.preventDefault();
    if (!isSystemAdmin) return;
    setSecondaryMsg(null);
    setSecondaryError(null);
    setSecondaryBusy(true);
    try {
      const data = await apiPut<{ detail: string; warning: string | null }>(
        "/backup/settings/",
        { secondary_dir: secondaryDir ?? secondaryHealth?.secondary_dir ?? "" },
      );
      setSecondaryMsg(data.warning ? `${data.detail} ${data.warning}` : data.detail);
      setReloadKey((k) => k + 1);
    } catch (err) {
      setSecondaryError(err instanceof Error ? err.message : "تعذّر حفظ مجلد النسخة الثانية.");
    } finally {
      setSecondaryBusy(false);
    }
  };

  // -- الاستعادة --
  // -- الاستعادة: خطوة رفع الملف ورمز التأكيد، ثم خطوة التأكيد --
  const [restoreFile, setRestoreFile] = useState<File | null>(null);
  const [restoreBusy, setRestoreBusy] = useState(false);
  const [restoreProgress, setRestoreProgress] = useState<TransferProgress | null>(null);
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [restoreTicket, setRestoreTicket] = useState<RestoreTicket | null>(null);
  const [restorePassword, setRestorePassword] = useState("");
  const [restoreTyped, setRestoreTyped] = useState("");
  const [restoreConfirmBusy, setRestoreConfirmBusy] = useState(false);
  const [restoreResult, setRestoreResult] = useState<{
    previous_database: string;
    restored_from: string;
    /** تحذيرات الاستعادة: ترقيم رجع لتاريخ النسخة، مرفقات ناقصة... */
    warnings?: string[];
  } | null>(null);

  const uploadRestore = async (e: FormEvent) => {
    e.preventDefault();
    if (!canHandleFullBackup) return;
    if (!restoreFile) return;
    setRestoreBusy(true);
    setRestoreError(null);
    setRestoreResult(null);
    setRestoreProgress(null);
    try {
      const form = new FormData();
      form.append("file", restoreFile);
      const data = await apiUploadFormProgress<RestoreTicket>("/backup/restore/", form, setRestoreProgress);
      setRestoreTicket(data);
      setRestorePassword("");
      setRestoreTyped("");
      setRestoreFile(null);
    } catch (err) {
      setRestoreError(err instanceof Error ? err.message : "تعذّر رفع ملف النسخة.");
    } finally {
      setRestoreBusy(false);
    }
  };

  const confirmRestore = async () => {
    if (!canHandleFullBackup) return;
    if (!restoreTicket) return;
    setRestoreConfirmBusy(true);
    setRestoreError(null);
    try {
      const data = await apiPost<{
        previous_database: string;
        restored_from: string;
        warnings?: string[];
      }>("/backup/restore/confirm/", {
        token: restoreTicket.token,
        password: restorePassword,
        confirmation: restoreTyped,
      });
      setRestoreResult(data);
      setRestoreTicket(null);
      setRestorePassword("");
      setRestoreTyped("");
      setReloadKey((k) => k + 1);
    } catch (err) {
      setRestoreError(err instanceof Error ? err.message : "تعذّرت الاستعادة.");
    } finally {
      setRestoreConfirmBusy(false);
    }
  };

  // إلغاء خادمي (بند ٢٩): يبطل الرمز ويحذف الملف المحجوز، لا مسح الشاشة فقط.
  const cancelRestore = async () => {
    if (!restoreTicket) {
      setRestorePassword("");
      setRestoreTyped("");
      return;
    }
    setRestoreConfirmBusy(true);
    setRestoreError(null);
    try {
      await apiPost("/backup/restore/cancel/", { token: restoreTicket.token });
      setRestoreTicket(null);
      setRestorePassword("");
      setRestoreTyped("");
    } catch (err) {
      setRestoreError(err instanceof Error ? err.message : "تعذّر إلغاء طلب الاستعادة.");
    } finally {
      setRestoreConfirmBusy(false);
    }
  };

  // -- قواعد الرجوع (بند ٣٣): أحجامها وحذفها من الشاشة لا يدويًا --
  type PreviousDatabase = { name: string; size_bytes: number; created_at: string | null };
  const previousDbs = useLoad<{ previous_databases: PreviousDatabase[] }>(
    () =>
      canHandleFullBackup
        ? apiGet<{ previous_databases: PreviousDatabase[] }>("/backup/previous-databases/")
        : Promise.resolve({ previous_databases: [] }),
    [reloadKey, canHandleFullBackup],
  );
  const [prevDbError, setPrevDbError] = useState<string | null>(null);
  const deletePreviousDb = async (db: PreviousDatabase) => {
    const typed = window.prompt(
      `حذف قاعدة الرجوع نهائيًا (${fmtSize(db.size_bytes)}). اكتب اسمها حرفيًا للتأكيد:`,
      "",
    );
    if (typed == null) return;
    setPrevDbError(null);
    if (typed.trim() !== db.name) {
      setPrevDbError("الاسم المكتوب لا يطابق اسم قاعدة الرجوع — لم يُحذف شيء.");
      return;
    }
    try {
      await apiDelete(`/backup/previous-databases/${encodeURIComponent(db.name)}/`, {
        confirmation: typed.trim(),
      });
      setReloadKey((k) => k + 1);
    } catch (err) {
      setPrevDbError(err instanceof Error ? err.message : "تعذّر حذف قاعدة الرجوع.");
    }
  };

  // مؤشر تقدم الخادم (بند ٣٨): أثناء نسخ/استعادة يُعاد جلب الحالة كل
  // ٣ ثوانٍ فيظهر الطور والزمن المنقضي بدل وقوف صامت.
  const serverProgress = st?.progress ?? null;
  useEffect(() => {
    if (!dlBusy && !restoreConfirmBusy && !serverProgress?.running) return;
    const timer = window.setInterval(() => setReloadKey((k) => k + 1), 3000);
    return () => window.clearInterval(timer);
  }, [dlBusy, restoreConfirmBusy, serverProgress?.running]);

  // -- التصفير --
  const [resetReq, setResetReq] = useState<ResetRequestData | null>(null);
  const [reqBusy, setReqBusy] = useState(false);
  const [reqError, setReqError] = useState<string | null>(null);
  const [managerPassword, setManagerPassword] = useState("");
  const [typedName, setTypedName] = useState("");
  const [companyBackupAck, setCompanyBackupAck] = useState(false);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [confirmError, setConfirmError] = useState<string | null>(null);
  const [resetDone, setResetDone] = useState<ResetSummary | null>(null);

  const requestReset = async () => {
    if (!isSystemAdmin) return;
    setReqBusy(true);
    setReqError(null);
    try {
      const data = await apiPost<ResetRequestData>("/backup/reset/request/", {});
      setResetReq(data);
      setManagerPassword("");
      setTypedName("");
      setCompanyBackupAck(false);
      setReloadKey((k) => k + 1);
    } catch (e) {
      setReqError(e instanceof Error ? e.message : "تعذّر طلب التصفير.");
    } finally {
      setReqBusy(false);
    }
  };

  const confirmReset = async () => {
    if (!isSystemAdmin) return;
    if (!resetReq) return;
    setConfirmBusy(true);
    setConfirmError(null);
    try {
      const data = await apiPost<ResetSummary>("/backup/reset/confirm/", {
        token: resetReq.token,
        password: managerPassword,
        confirmation: typedName,
        company_backup_acknowledged: companyBackupAck,
      });
      setResetDone(data);
      setResetReq(null);
    } catch (e) {
      setConfirmError(e instanceof Error ? e.message : "تعذّر التصفير.");
    } finally {
      setConfirmBusy(false);
    }
  };

  if (permLoading) return <Loading label="جارٍ التحقق من الصلاحيات…" />;
  if (!canView) {
    return (
      <div>
        <div className="mb-3">
        <Link className="btn btn-outline-primary" to="/backup/company">
          نسخة احتياطية لكل شركة على حدة
        </Link>
      </div>
      <PageHeader
          title="النسخ الاحتياطي والتصفير"
          subtitle="نسخة كاملة للتنصيب (للمالك) — كل الشركات، واستعادتها، وتصفير البرنامج"
        />
        <Card>
          <Notice tone="warning">ليس لديك صلاحية عرض النسخ الاحتياطي.</Notice>
        </Card>
      </div>
    );
  }

  if (status.loading) return <Loading label="جارٍ تحميل حالة النسخ…" />;
  if (status.error) return <ErrorBox message={status.error} />;


  return (
    <div>
      <PageHeader
        title="النسخ الاحتياطي والتصفير"
        subtitle="نسخة كاملة من بيانات الشركة، واستعادتها، وتصفير البرنامج"
      />

      {!isSystemAdmin ? (
        <Card title="صلاحية محدودة">
          <p className="muted">
            إدارة جداول النسخ والتصفير ووجهة النسخة الثانية تحتاج صلاحية إدارة النسخ على مستوى الشركة.
            تنزيل نسخة قاعدة البيانات الكاملة واستعادتها متاحان للمشرف العام فقط.
          </p>
        </Card>
      ) : null}

      {resetDone ? (
        <Card title="تم التصفير بنجاح">
          <p>
            تم مسح كل بيانات العمل ({resetDone.total_deleted} صفًا) من الشركة
            «{resetDone.company_name}»، وبقي {resetDone.users_kept} مستخدمًا
            (منهم حسابك) — يمكنك الآن إنشاء شركة جديدة.
          </p>
          <p className="muted">
            النسخة الاحتياطية التلقائية محفوظة: {resetDone.backup.filename} (
            {fmtSize(resetDone.backup.size)}). تنزيلها متاح للمشرف العام.
          </p>
          <Button variant="primary" type="button" onClick={() => navigate("/setup", { replace: true })}
          >
            إنشاء شركة جديدة
          </Button>
        </Card>
      ) : (
        <>
          <Card title="النسخة الاحتياطية">
            {/* واجهة مدير شركة: الحجم والنتيجة أولًا، واسم قاعدة البيانات
                وأدوات الخادم خلف «تفاصيل متقدمة» مطوية. */}
            <p className="muted">
              حجم البيانات الحالي: <strong>{fmtSize(st?.size_bytes)}</strong> —
              النسخة الكاملة للتنصيب تشمل كل الشركات وتُحفظ مشفّرة. نسخة
              الشركة وحدها (تصدير مشفّر بكلمة سر) من صفحة «نسخة احتياطية لكل
              شركة».
            </p>
            <details className="advanced-details">
              <summary>تفاصيل متقدمة</summary>
              <div className="muted small">
                {st?.database ? (
                  <p>
                    قاعدة البيانات: <strong dir="ltr">{st.database}</strong>
                    {st?.host ? <> — الخادم: <span dir="ltr">{st.host}</span></> : null}
                  </p>
                ) : null}
                {canHandleFullBackup &&
                (!st?.pg_tools?.pg_dump || !st.pg_tools.pg_restore) ? (
                  <p className="text-danger">
                    أدوات PostgreSQL (pg_dump/pg_restore) غير متوفرة في بيئة
                    التشغيل — راجع Dockerfile.
                  </p>
                ) : null}
              </div>
            </details>
            {canHandleFullBackup ? (
              <div className="row-between">
                <Button variant="primary" type="button" disabled={dlBusy || !st?.pg_tools?.pg_dump} onClick={downloadBackup}>
                  {dlBusy ? "جارٍ إنشاء النسخة…" : "تحميل نسخة احتياطية"}
                </Button>
                {dlInfo ? (
                  <span className="muted small">
                    آخر نسخة: {dlInfo.filename} ({fmtSize(dlInfo.size)})
                  </span>
                ) : null}
              </div>
            ) : null}
            <TransferProgressBar progress={dlProgress} label="تقدّم التنزيل" />
            {serverProgress?.running ? (
              <p className="muted small" role="status">
                عملية على الخادم: {serverProgress.label || serverProgress.phase} — منذ{" "}
                {serverProgress.elapsed_seconds} ثانية.
              </p>
            ) : null}
            <ErrorBox message={dlError} />
            {isSystemAdmin && st && st.auto_backups.length > 0 ? (
              <>
                <h4>النسخ التلقائية المحفوظة</h4>
                <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>الملف</th>
                      <th className="num">الحجم</th>
                      <th>التاريخ</th>
                      {canHandleFullBackup && <th>تحميل</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {st.auto_backups.map((b) => (
                      <tr key={b.filename}>
                        <td>{b.filename}</td>
                        <td className="num">{fmtSize(b.size)}</td>
                        <td className="nowrap">{fmtDateTimeDMY(b.created_at)}</td>
                        {canHandleFullBackup && b.download_url && <td>
                          <Button variant="outline-secondary" size="sm" type="button" onClick={() =>
                              void downloadFile(b.download_url, b.filename)
                            }
                          >
                            تحميل
                          </Button>
                        </td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
                </div>
              </>
            ) : null}
          </Card>

          <Card title="نسخة ثانية على درايف آخر">
            <p className="muted">
              كل نسخة جديدة (يدوية أو مجدولة أو قبل التصفير) تُنسخ أيضًا إلى هذا
              المجلد. الأفضل أن يكون على قرص آخر غير قرص البرنامج (أو قرص شبكة)،
              حتى لا تضيع النسختان معًا لو تعطّل القرص. اتركه فارغًا للإيقاف.
            </p>
            {isSystemAdmin ? (
              <form onSubmit={saveSecondary} className="form-grid">
                <label className="field field-wide">
                  <span>مجلد النسخة الثانية</span>
                  <input
                    dir="ltr"
                    value={secondaryDir ?? secondaryHealth?.secondary_dir ?? ""}
                    onChange={(e) => setSecondaryDir(e.target.value)}
                    placeholder="مثال: مجلد على قرص آخر"
                  />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={secondaryBusy}>
                    {secondaryBusy ? "جارٍ الحفظ…" : "حفظ الوجهة الثانية"}
                  </Button>
                </div>
              </form>
            ) : null}
            {secondaryMsg && <div className="success-box">{secondaryMsg}</div>}
            <ErrorBox message={secondaryError} />
            {secondaryHealth?.warning ? (
              <div className="error-box">{secondaryHealth.warning}</div>
            ) : null}
            {secondaryHealth?.last_status ? (
              <p className="muted small">
                آخر نسخة ثانية:{" "}
                {secondaryHealth.last_status === "OK" ? "ناجحة" : "فاشلة"}
                {secondaryHealth.last_at
                  ? ` — ${fmtDateTimeDMY(secondaryHealth.last_at)}`
                  : ""}
                {secondaryHealth.last_error
                  ? ` — ${secondaryHealth.last_error}`
                  : ""}
              </p>
            ) : (
              // بلا حالة (وجهة غير مضبوطة أو خادم لا يرسلها بعد): تظهر حالة
              // افتراضية بدل فراغ، فلا يظن مدير النسخ أن الشاشة لا تعمل.
              <p className="muted small">
                {secondaryHealth?.secondary_dir
                  ? "لم تُنسخ نسخة ثانية بعد."
                  : "لا توجد وجهة نسخة ثانية مضبوطة."}
              </p>
            )}
          </Card>

          {/* وجهة خارجية + إشعارات: إدارة على مستوى الشركة فقط (نفس صلاحية
              إعدادات الوجهة الثانية). */}
          {isSystemAdmin ? <BackupExternalSettings /> : null}

          {pkg && !pkg.complete ? (
            <Notice tone="danger">
              <strong>تحذير: النسخة الحالية غير مكتملة.</strong>
              <div className="small" style={{ whiteSpace: "pre-line", marginTop: "0.35rem" }}>
                {pkg.warning || pkg.missing.join("\n")}
              </div>
              <div className="small" style={{ marginTop: "0.35rem" }}>{pkg.backup_key_note}</div>
            </Notice>
          ) : pkg ? (
            <Notice tone="warning">
              النسخة تشمل قاعدة البيانات والمرفقات ({pkg.media.files} ملف) والمفاتيح والترخيص.{" "}
              {pkg.backup_key_note}
            </Notice>
          ) : null}

          <Card title="النسخ المجدولة">
            <p className="muted">
              جدول يأخذ نسخة تلقائية في الوقت الذي تختاره، ويحتفظ بآخر عدد
              تحدده من النسخ. النسخ المجدولة ينفّذها مجدول النظام على جهاز
              الخادم — راجع «تفاصيل متقدمة» لطريقة التفعيل.
            </p>
            <details className="advanced-details">
              <summary>تفاصيل متقدمة</summary>
              <p className="muted small">
                التفعيل على جهاز الخادم بسكربت{" "}
                <code dir="ltr">install-backup-scheduler.ps1</code> المرفق مع
                الحزمة (يسجّل مهمة كل ساعة في{" "}
                <span dir="ltr">Task Scheduler</span> على{" "}
                <code dir="ltr">erp-backend.exe run_scheduled_backups</code>
                ) — حزمة العميل بلا Python ولا manage.py. في شجرة تطوير:
                الأمر نفسه بصيغة{" "}
                <code dir="ltr">python manage.py run_scheduled_backups</code>{" "}
                كل ساعة من <span dir="ltr">cron</span>. لا يوجد خادم خلفية
                دائم داخل البرنامج.
              </p>
            </details>
            {schedulerHealth ? (
              schedulerHealth.setup_ok ? (
                <div className="success-box">
                  المجدول يعمل: آخر نجاح{" "}
                  {schedulerHealth.last_success_at ? fmtDateTimeDMY(schedulerHealth.last_success_at) : "—"}،
                  التشغيل التالي{" "}
                  {schedulerHealth.next_due_at ? fmtDateTimeDMY(schedulerHealth.next_due_at) : "—"}.
                </div>
              ) : (
                <div className="error-box">
                  {!schedulerHealth.configured
                    ? "لا يوجد جدول مفعّل بعد — أنشئ جدولًا، ثم فعّل مجدول النسخ على الخادم (تفاصيل متقدمة)."
                    : schedulerHealth.failed_schedules > 0
                      ? `تنبيه للمدير: فشلت النسخة المجدولة — ${schedulerHealth.last_error || "خطأ غير معروف"} (تُعاد المحاولة تلقائيًا).`
                      : schedulerHealth.secondary_failed
                        ? "تنبيه للمدير: النسخة الأساسية نجحت لكن النسخ إلى الوجهة الثانية فشل — راجع مجلد الوجهة الثانية (تُعاد محاولتها تلقائيًا)."
                        : "تنبيه للمدير: الجدول متأخر ولم يُنفَّذ — مجدول النسخ على الخادم لا يعمل غالبًا."}{" "}
                  آخر تشغيل: {schedulerHealth.last_run_at ? fmtDateTimeDMY(schedulerHealth.last_run_at) : "لم يُنفَّذ أبدًا"}،
                  آخر نجاح: {schedulerHealth.last_success_at ? fmtDateTimeDMY(schedulerHealth.last_success_at) : "—"}،
                  التالي: {schedulerHealth.next_due_at ? fmtDateTimeDMY(schedulerHealth.next_due_at) : "—"}.{" "}
                  {schedulerHealth.setup_hint}
                </div>
              )
            ) : null}
            {schedulerHealth && !schedulerHealth.restore_trial_due ? (
              <p className="muted small">
                {schedulerHealth.last_restore_trial_at
                  ? `آخر تجربة استعادة دورية: ${fmtDateTimeDMY(schedulerHealth.last_restore_trial_at)} — ${
                      schedulerHealth.last_restore_trial_ok ? "ناجحة" : "فاشلة"
                    }${schedulerHealth.last_restore_trial_file ? ` (${schedulerHealth.last_restore_trial_file})` : ""}.`
                  : "لم تُجرَ تجربة استعادة دورية بعد — تُسجَّل تلقائيًا كل أسبوع بعد تفعيل مجدول النسخ على الخادم."}
              </p>
            ) : null}
            {schedulerHealth?.backup_dir_moved ? (
              <Notice tone="warning">{schedulerHealth.backup_dir_message}</Notice>
            ) : null}
            {schedulerHealth?.restore_trial_due ? (
              <Notice tone="warning">{schedulerHealth.restore_trial_message}</Notice>
            ) : null}
            <ErrorBox message={schedError} />
            {isSystemAdmin ? (
              <form onSubmit={saveSchedule} className="form-grid">
                <label>
                  التكرار
                  <select value={schedFreq} onChange={(e) => setSchedFreq(e.target.value)}>
                    <option value="daily">يوميًا</option>
                    <option value="weekly">أسبوعيًا</option>
                  </select>
                </label>
                {schedFreq === "weekly" && (
                  <label>
                    اليوم
                    <select value={schedWeekday} onChange={(e) => setSchedWeekday(e.target.value)}>
                      <option value="0">الاثنين</option>
                      <option value="1">الثلاثاء</option>
                      <option value="2">الأربعاء</option>
                      <option value="3">الخميس</option>
                      <option value="4">الجمعة</option>
                      <option value="5">السبت</option>
                      <option value="6">الأحد</option>
                    </select>
                  </label>
                )}
                <label>
                  الوقت
                  <TimeInput value={schedTime} onChange={setSchedTime} ariaLabel="الوقت" />
                </label>
                <label>
                  الاحتفاظ بآخر N نسخة
                  <input
                    type="number"
                    min={1}
                    max={30}
                    value={schedKeep}
                    onChange={(e) => setSchedKeep(e.target.value)}
                  />
                </label>
                <div className="form-actions">
                  <Button variant="primary" type="submit" disabled={schedBusy}>
                    {schedBusy ? "جارٍ الحفظ…" : editingScheduleId != null ? "حفظ تعديل الجدول" : "إضافة جدول"}
                  </Button>
                  {editingScheduleId != null ? (
                    <Button variant="outline-secondary" type="button" onClick={() => setEditingScheduleId(null)}>
                      إلغاء التعديل
                    </Button>
                  ) : null}
                </div>
              </form>
            ) : null}
            {(schedules.data ?? []).length > 0 && (
              <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الجدول</th>
                    <th className="num">الوقت</th>
                    <th className="num">الاحتفاظ</th>
                    <th>آخر تشغيل</th>
                    <th>آخر نجاح</th>
                    <th>التالي</th>
                    <th>الحالة</th>
                    {isSystemAdmin ? <th>إجراءات</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {(schedules.data ?? []).map((s) => (
                    <tr key={s.id}>
                      <td>
                        {s.frequency_display}
                        {s.frequency === "weekly" ? ` — ${s.weekday_display}` : ""}
                      </td>
                      <td className="num" dir="ltr">{s.time_of_day}</td>
                      <td className="num">{s.keep_n}</td>
                      <td>
                        {s.last_run_at ? fmtDateTimeDMY(s.last_run_at) : "—"}
                        {s.consecutive_failures > 0 ? (
                          <div className="muted small">
                            فاشلة ({s.consecutive_failures}) — {s.last_error}
                          </div>
                        ) : null}
                        {s.overdue ? <div className="muted small">متأخرة — مجدول النسخ على الخادم لا يعمل</div> : null}
                      </td>
                      <td className="nowrap">{s.last_success_at ? fmtDateTimeDMY(s.last_success_at) : "—"}</td>
                      <td className="nowrap">{s.next_due_at ? fmtDateTimeDMY(s.next_due_at) : "—"}</td>
                      <td>
                        <StatusBadge tone={s.is_active ? "green" : "grey"}>
                          {s.is_active ? "مفعّل" : "موقوف"}
                        </StatusBadge>
                      </td>
                      {isSystemAdmin ? <td>
                          <div className="row-actions">
                            <Button variant="primary" size="sm" type="button" onClick={() => toggleSchedule(s)}>
                              {s.is_active ? "إيقاف" : "تفعيل"}
                            </Button>
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => editSchedule(s)}>
                              تعديل
                            </Button>
                            <Button variant="danger" size="sm" type="button" onClick={() => deleteSchedule(s)}
                            >
                              حذف
                            </Button>
                          </div>
                      </td> : null}
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
            <h4>سجل التشغيل</h4>
            <div className="row-between">
              <label>
                الحالة{" "}
                <select
                  value={runsStatus}
                  onChange={(e) => {
                    setRunsStatus(e.target.value);
                    setRunsPage(1);
                  }}
                >
                  <option value="">كل الحالات</option>
                  <option value="OK">ناجحة</option>
                  <option value="PARTIAL">جزئية</option>
                  <option value="FAILED">فاشلة</option>
                  <option value="RUNNING">جارٍ</option>
                  <option value="SKIPPED">تم تخطيها</option>
                </select>
              </label>
              <span className="muted small">
                {runsCount} تشغيلًا — صفحة {runsPage} من {runsPages}{" "}
                <Button variant="outline-secondary" size="sm" type="button" disabled={runsPage <= 1} onClick={() => setRunsPage((page) => page - 1)}>
                  السابق
                </Button>{" "}
                <Button variant="outline-secondary" size="sm" type="button" disabled={runsPage >= runsPages} onClick={() => setRunsPage((page) => page + 1)}>
                  التالي
                </Button>
              </span>
            </div>
            {runsRows.length === 0 ? (
              <EmptyState title="لم يُنفَّذ أي تشغيل مجدول بعد." />
            ) : (
              <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الملف</th>
                    <th className="num">الحجم</th>
                    <th>الحالة</th>
                    <th>بدأ</th>
                    <th className="num">المدة</th>
                  </tr>
                </thead>
                <tbody>
                  {runsRows.map((r) => (
                    <tr key={r.id}>
                      <td>{r.filename || "—"}</td>
                      <td className="num">{fmtSize(r.size_bytes)}</td>
                      <td>
                        <StatusBadge
                          tone={r.status === "OK" ? "green" : r.status === "FAILED" ? "red" : "blue"}
                        >
                          {r.status_display}
                        </StatusBadge>
                        {r.attempts && r.attempts > 1 ? ` (${r.attempts} محاولات)` : ""}
                        {r.error ? <div className="muted small">{r.error}</div> : null}
                        {r.secondary_status ? (
                          <div className="muted small">
                            النسخة الثانية: {r.secondary_status === "OK" ? "ناجحة" : "فاشلة"}
                            {r.secondary_error ? ` — ${r.secondary_error}` : ""}
                          </div>
                        ) : null}
                        {r.package ? (
                          r.package.complete ? (
                            <div className="muted small">
                              الحزمة كاملة: قاعدة البيانات + المرفقات + المفاتيح + الترخيص
                            </div>
                          ) : (
                            <div className="small" style={{ color: "#b42318" }}>
                              الحزمة ناقصة: {r.package.missing.join(" | ")}
                            </div>
                          )
                        ) : null}
                      </td>
                      <td className="nowrap">{fmtDateTimeDMY(r.started_at)}</td>
                      <td className="num">
                        {r.duration_seconds == null
                          ? "—"
                          : r.duration_seconds < 60
                            ? `${r.duration_seconds} ث`
                            : `${Math.floor(r.duration_seconds / 60)} د ${r.duration_seconds % 60} ث`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
          </Card>

          {canHandleFullBackup ? (
            <Card title="استعادة نسخة احتياطية">
              <p className="muted">
                الاستعادة تستبدل قاعدة البيانات كلها (كل الشركات) بالنسخة
                المرفوعة، وتتم على خطوتين: رفع الملف وإصدار رمز تأكيد (بلا أي
                تغيير)، ثم كلمة سر المشرف العام وكتابة اسم قاعدة البيانات. تُرفض
                أي نسخة ليست من هذا البرنامج، وتُحفظ القاعدة الحالية باسم احتياطي
                قبل التبديل. سيُقطع اتصال المستخدمين الآخرين أثناء الاستعادة.
              </p>
              {!restoreTicket ? (
                <form className="form-col" onSubmit={uploadRestore}>
                  <label className="field">
                    <span>ملف النسخة (.dump)</span>
                    <input
                      type="file"
                      accept=".dump"
                      onChange={(e) => setRestoreFile(e.target.files?.[0] ?? null)}
                    />
                  </label>
                  <Button variant="primary" className="btn-warning" type="submit" disabled={restoreBusy || !restoreFile}>
                    {restoreBusy ? "جارٍ رفع الملف والتحقق منه…" : "رفع الملف ومتابعة التأكيد"}
                  </Button>
                  <TransferProgressBar progress={restoreProgress} label="تقدّم الرفع" />
                </form>
              ) : (
                <div className="form-col">
                  <p>
                    <StatusBadge tone="green">تم التحقق من الملف</StatusBadge>{" "}
                    {restoreTicket.filename} ({fmtSize(restoreTicket.size)}) — أكمل
                    التأكيد خلال {restoreTicket.expires_in_minutes} دقائق.
                  </p>
                  {restoreTicket.package &&
                  (restoreTicket.package.database || restoreTicket.package.app_version) ? (
                    <p className="muted small">
                      هوية النسخة: قاعدة «{restoreTicket.package.database || "؟"}»
                      {restoreTicket.package.company_id
                        ? ` — شركة رقم ${restoreTicket.package.company_id}`
                        : ""}
                      {restoreTicket.package.app_version
                        ? ` — إصدار البرنامج ${restoreTicket.package.app_version}`
                        : ""}
                      . تأكد أنها النسخة المقصودة قبل التأكيد.
                    </p>
                  ) : null}
                  {restoreTicket.package ? (
                    <div className="muted small">
                      <p>
                        بيان الحزمة: قاعدة «{restoreTicket.package.database || "غير مذكورة"}»
                        {restoreTicket.package.company_id != null
                          ? ` — شركة رقم ${restoreTicket.package.company_id}`
                          : ""}
                        {restoreTicket.package.created_at
                          ? ` — أُخذت ${fmtDateTimeDMY(restoreTicket.package.created_at)}`
                          : ""}
                        {restoreTicket.package.app_version
                          ? ` — إصدار البرنامج ${restoreTicket.package.app_version}`
                          : ""}
                        {restoreTicket.package.legacy ? " — نسخة قديمة: قاعدة بيانات فقط" : ""}
                      </p>
                      {restoreTicket.package.missing.length > 0 ? (
                        <div className="alert alert-warning" role="alert">
                          <strong>ما ينقص هذه الحزمة قبل أن تؤكد:</strong>
                          <ul>
                            {restoreTicket.package.missing.map((item) => (
                              <li key={item}>{item}</li>
                            ))}
                          </ul>
                        </div>
                      ) : (
                        <p>الحزمة كاملة: قاعدة البيانات + المرفقات + المفاتيح + الترخيص.</p>
                      )}
                    </div>
                  ) : null}
                  <label className="field">
                    <span>كلمة سر المشرف العام</span>
                    <input
                      type="password"
                      autoComplete="current-password"
                      value={restorePassword}
                      onChange={(e) => setRestorePassword(e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span>
                      اكتب اسم قاعدة البيانات «{restoreTicket.confirmation}» للتأكيد
                    </span>
                    <input
                      value={restoreTyped}
                      onChange={(e) => setRestoreTyped(e.target.value)}
                      placeholder={restoreTicket.confirmation}
                    />
                  </label>
                  <Button variant="danger" type="button" disabled={ restoreConfirmBusy || !restorePassword || restoreTyped.trim() !== restoreTicket.confirmation } onClick={confirmRestore}>
                    {restoreConfirmBusy ? "جارٍ الاستعادة…" : "تنفيذ الاستعادة"}
                  </Button>
                  <Button variant="outline-secondary" type="button" disabled={restoreConfirmBusy} onClick={cancelRestore}>
                    إلغاء الطلب وحذف الملف المحجوز
                  </Button>
                </div>
              )}
              <ErrorBox message={restoreError} />
              {restoreResult ? (
                <>
                  <p>
                    <StatusBadge tone="green">تمت الاستعادة</StatusBadge> من{" "}
                    {restoreResult.restored_from} — القاعدة القديمة محفوظة باسم{" "}
                    <code>{restoreResult.previous_database}</code> (تُدار من قائمة
                    قواعد الرجوع أسفل بعد التأكد من سلامة البيانات).
                  </p>
                  {restoreResult.warnings && restoreResult.warnings.length > 0 ? (
                    <div className="alert alert-warning" role="alert">
                      <strong>اقرأ قبل أن تكمل العمل:</strong>
                      <ul>
                        {restoreResult.warnings.map((warning) => (
                          <li key={warning}>{warning}</li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </>
              ) : null}
              {(previousDbs.data?.previous_databases ?? []).length > 0 ? (
                <>
                  <h4>قواعد الرجوع</h4>
                  <ErrorBox message={prevDbError} />
                  <div className="table-wrap">
                    <table className="table">
                      <thead>
                        <tr>
                          <th>القاعدة</th>
                          <th className="num">الحجم</th>
                          <th>أُنشئت</th>
                          <th>إجراءات</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(previousDbs.data?.previous_databases ?? []).map((db) => (
                          <tr key={db.name}>
                            <td><code>{db.name}</code></td>
                            <td className="num">{fmtSize(db.size_bytes)}</td>
                            <td className="nowrap">{db.created_at ? fmtDateTimeDMY(db.created_at) : "—"}</td>
                            <td>
                              <Button variant="danger" size="sm" type="button" onClick={() => void deletePreviousDb(db)}>
                                حذف
                              </Button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : null}
            </Card>
          ) : null}

          {isSystemAdmin ? (
            <Card title="تصفير البرنامج — منطقة خطر">
              <p className="muted">
                يمسح <strong>بيانات العمل في الشركة الحالية</strong> ومعاملاتها
                وملفاتها ومستنداتها. يُحتفظ فقط بحسابات المستخدمين (ومنها حسابك)
                وإعدادات النظام اللازمة للدخول والبدء من جديد. قبل أي مسح،
                يأخذ البرنامج <strong>نسخة احتياطية تلقائية</strong> ويعرضها لك
                — والتصفير لا يتم إلا بكلمة سر مدير الشركة + كتابة اسم الشركة.
              </p>
              {!resetReq ? (
                <>
                  <Button variant="danger" type="button" disabled={reqBusy} onClick={requestReset}>
                    {reqBusy ? "جارٍ إنشاء النسخة الاحتياطية…" : "طلب التصفير"}
                  </Button>
                  <ErrorBox message={reqError} />
                </>
              ) : (
                <>
                  <p>
                    <StatusBadge tone="green">تم إنشاء النسخة الاحتياطية</StatusBadge>{" "}
                    {resetReq.backup.filename} ({fmtSize(resetReq.backup.size)}،{" "}
                    {fmtDateTimeDMY(resetReq.backup.created_at)})
                  </p>
                  {canHandleFullBackup && resetReq.backup.download_url && <Button variant="outline-secondary" type="button" onClick={() =>
                      void downloadFile(
                        resetReq.backup.download_url,
                        resetReq.backup.filename,
                      )
                    }
                  >
                    حمّل النسخة الاحتياطية قبل التصفير
                  </Button>}
                  {resetReq.company_backup?.download_url && (
                    <>
                      <Button variant="outline-secondary" type="button" onClick={() =>
                          void downloadFile(
                            resetReq.company_backup!.download_url,
                            resetReq.company_backup!.filename,
                          )
                        }
                      >
                        حمّل نسخة شركتك قبل التصفير
                      </Button>
                      {resetReq.company_backup.one_time_password && (
                        <p className="muted">
                          كلمة سر فك الحزمة: <code>{resetReq.company_backup.one_time_password}</code>{" "}
                          — تُعرض مرة واحدة، احفظها خارج البرنامج.
                        </p>
                      )}
                    </>
                  )}
                  <ErrorBox message={dlError} />
                  <p className="muted">
                    سيُمسح {resetReq.counts.total_rows} صفًا من الشركة «
                    {resetReq.company_name}»
                    {resetReq.active_sessions > 0
                      ? ` — تنبيه: يوجد ${resetReq.active_sessions} جلسة دخول نشطة لمستخدمي الشركة.`
                      : " — لا توجد جلسات نشطة لمستخدمين آخرين."}{" "}
                    الرمز صالح {resetReq.expires_in_minutes} دقائق فقط.
                  </p>
                  {resetReq.company_backup && (
                    <label className="field">
                      <span>
                        <input
                          type="checkbox"
                          checked={companyBackupAck}
                          onChange={(e) => setCompanyBackupAck(e.target.checked)}
                        />{" "}
                        نزّلت نسخة شركتي وحفظت كلمة سر فكّها خارج البرنامج *
                      </span>
                    </label>
                  )}
                  <label className="field">
                    <span>كلمة سر مدير الشركة *</span>
                    <input
                      type="password"
                      value={managerPassword}
                      onChange={(e) => setManagerPassword(e.target.value)}
                      autoComplete="current-password"
                    />
                  </label>
                  <label className="field">
                    <span>اكتب اسم الشركة حرفيًا للتأكيد *</span>
                    <input
                      value={typedName}
                      onChange={(e) => setTypedName(e.target.value)}
                      placeholder={resetReq.company_name}
                    />
                  </label>
                  <div className="row-between">
                    <Button variant="outline-secondary" type="button" onClick={() => setResetReq(null)}
                    >
                      إلغاء
                    </Button>
                    <Button variant="danger" type="button" disabled={ confirmBusy || !managerPassword || typedName.trim() !== resetReq.company_name || (!!resetReq.company_backup && !companyBackupAck) } onClick={confirmReset}>
                      {confirmBusy ? "جارٍ التصفير…" : "تأكيد التصفير نهائيًا"}
                    </Button>
                  </div>
                  <ErrorBox message={confirmError} />
                </>
              )}
            </Card>
          ) : null}
        </>
      )}
    </div>
  );
}
