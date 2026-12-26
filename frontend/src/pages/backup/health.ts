import type {
  BackupSchedulerStatus,
  BackupStatus,
  SecondaryBackupInfo,
} from "../../api";

/**
 * الحالة الصحية للنسخ تأتي الآن في كائن `backup_health` من الخادم، والحقول
 * القديمة (`secondary` / `scheduler`) أُزيلت من رد مدير النسخ الفرعي — فكان
 * مدير النسخ الفرعي يفتح الشاشة فلا يرى أي حالة نسخ.
 *
 * الشكل النهائي لـ`backup_health` لسه بيتظبط على الخادم، فنقبل الثلاثة:
 *   1) مضمّن:  { secondary: {...}, scheduler: {...} }
 *   2) مسطّح:  { secondary_dir, last_secondary_status, ..., scheduler_* }
 *   3) الحقول القديمة على رد الحالة نفسها (خادم قديم أو رد جزئي)
 * ولو ما فيش أي منها نرجّع null فتعرض الشاشة الحالة الافتراضية بلا كسر.
 */
export interface BackupHealth {
  secondary: SecondaryBackupInfo | null;
  scheduler: BackupSchedulerStatus | null;
}

type Loose = Record<string, unknown>;

function obj(value: unknown): Loose | null {
  return value && typeof value === "object" ? (value as Loose) : null;
}

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function num(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function bool(value: unknown): boolean {
  return value === true;
}

function readSecondary(source: Loose | null): SecondaryBackupInfo | null {
  if (!source) return null;
  const nested = obj(source.secondary);
  const raw = nested ?? source;
  const flat = !nested;
  const dir = str(raw.secondary_dir ?? (flat ? source.secondary_dir : ""));
  const status = str(
    raw.last_status ??
      (flat ? source.last_secondary_status : undefined) ??
      "",
  );
  const lastAt =
    (raw.last_at as string | null | undefined) ??
    (flat ? (source.last_secondary_at as string | null | undefined) : null) ??
    null;
  const error = str(
    raw.last_error ?? (flat ? source.last_secondary_error : undefined),
  );
  const warning =
    (raw.warning as string | null | undefined) ??
    (flat ? (source.secondary_warning as string | null | undefined) : null) ??
    null;
  // لا شيء يُعرض: لا مجلد ولا حالة ولا خطأ.
  if (!dir && !status && !error && !warning) return null;
  return {
    secondary_dir: dir,
    warning,
    last_status: status,
    last_error: error,
    last_at: lastAt,
  };
}

function readScheduler(source: Loose | null): BackupSchedulerStatus | null {
  if (!source) return null;
  const nested = obj(source.scheduler);
  const raw = nested ?? source;
  const flat = !nested;
  const configured = nested
    ? bool(raw.configured)
    : bool(source.scheduler_configured ?? source.configured);
  const lastRun =
    (raw.last_run_at as string | null | undefined) ??
    (flat ? (source.scheduler_last_run_at as string | null | undefined) : null) ??
    null;
  const lastSuccess =
    (raw.last_success_at as string | null | undefined) ??
    (flat
      ? (source.scheduler_last_success_at as string | null | undefined)
      : null) ??
    null;
  const nextDue =
    (raw.next_due_at as string | null | undefined) ??
    (flat ? (source.scheduler_next_due_at as string | null | undefined) : null) ??
    null;
  const failed = num(
    raw.failed_schedules ??
      (flat ? source.scheduler_failed_schedules : undefined),
  );
  const lastError = str(
    raw.last_error ?? (flat ? source.scheduler_last_error : undefined),
  );
  const setupOk = nested
    ? bool(raw.setup_ok)
    : bool(source.scheduler_setup_ok ?? (configured && !failed && lastSuccess));
  const active = num(
    raw.active_schedules ??
      (flat ? source.scheduler_active_schedules : undefined),
  );
  // حزمة العميل بلا Python/manage.py (حزمة ٥٣): الافتراضي أمر exe.
  const command = str(raw.command, "erp-backend.exe run_scheduled_backups");
  const hint = str(
    raw.setup_hint ??
      (flat ? source.scheduler_setup_hint : undefined),
    "شغّل مجدول النسخ على جهاز الخادم كل ساعة (تفاصيل متقدمة).",
  );
  const overdue = bool(
    raw.overdue ?? (flat ? source.scheduler_overdue : undefined),
  );
  const status = str(raw.last_status ?? (flat ? source.scheduler_last_status : undefined));
  if (!configured && !lastRun && !lastSuccess && !nextDue && !failed) {
    return null;
  }
  return {
    configured,
    active_schedules: active,
    setup_ok: setupOk,
    secondary_failed: bool(raw.secondary_failed),
    last_restore_trial_at:
      (raw.last_restore_trial_at as string | null | undefined) ?? null,
    last_restore_trial_ok:
      typeof raw.last_restore_trial_ok === "boolean"
        ? raw.last_restore_trial_ok
        : null,
    last_restore_trial_file: str(raw.last_restore_trial_file),
    // حالة التجربة والمجلد الفعلي: كانت في الرد ولا تصل للشاشة، فما كانش
    // فيه حاجة تقول إن التجربة وقفت أو إن النسخ اتنقلت بره مجلد البرنامج.
    restore_trial_due: bool(raw.restore_trial_due),
    restore_trial_age_days:
      typeof raw.restore_trial_age_days === "number"
        ? raw.restore_trial_age_days
        : null,
    restore_trial_message: str(raw.restore_trial_message),
    backup_dir: str(raw.backup_dir),
    backup_dir_configured: str(raw.backup_dir_configured),
    backup_dir_moved: bool(raw.backup_dir_moved),
    backup_dir_message: str(raw.backup_dir_message),
    overdue,
    failed_schedules: failed,
    last_run_at: lastRun,
    last_status: status,
    last_error: lastError,
    last_success_at: lastSuccess,
    next_due_at: nextDue,
    command,
    setup_hint: hint,
  };
}

/** يقرأ `backup_health` ويرجّع الحالتين، مع رجوع للحقول القديمة. */
export function readBackupHealth(
  status: BackupStatus | null | undefined,
): BackupHealth {
  const health = obj((status as unknown as Loose | null)?.backup_health);
  const legacy = status as unknown as Loose | null;
  const secondary =
    readSecondary(health) ?? readSecondary(legacy ? { secondary: legacy.secondary } : null);
  const scheduler =
    readScheduler(health) ??
    readScheduler(legacy ? { scheduler: legacy.scheduler } : null);
  return { secondary, scheduler };
}
