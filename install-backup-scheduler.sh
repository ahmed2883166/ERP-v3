#!/usr/bin/env bash
# تثبيت/فحص مجدول النسخ الاحتياطي على لينكس (cron كل ساعة).
#   ./install-backup-scheduler.sh           # تثبيت سطر cron
#   ./install-backup-scheduler.sh --check   # فحص فقط
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"
LINE="0 * * * * cd $ROOT/backend && $PYTHON manage.py run_scheduled_backups >> /var/log/erp-v3-backup.log 2>&1 # erp-v3-backups"
# أحداث التأمين المستحقة: تُطبَّق على ملفات الموظفين يوميًا (M-051)، وإلا
# بقيت الشاشات والتقارير على حالة قديمة لشركة لا تحسب مرتبات شهريًا.
INSURANCE_LINE="15 0 * * * cd $ROOT/backend && $PYTHON manage.py apply_due_insurance_events >> /var/log/erp-v3-insurance.log 2>&1 # erp-v3-insurance"

if [ "${1:-}" = "--check" ]; then
  if ! crontab -l 2>/dev/null | grep -q "erp-v3-backups"; then
    echo "سطر cron غير موجود — شغّل هذا السكربت بدون --check لتثبيته."
    exit 1
  fi
  echo "سطر cron موجود."
  if crontab -l 2>/dev/null | grep -q "erp-v3-insurance"; then
    echo "سطر cron أحداث التأمين موجود."
  else
    echo "سطر cron أحداث التأمين غير موجود — شغّل هذا السكربت بدون --check."
    INSURANCE_MISSING=1
  fi
  # الأمر نفسه لازم يكون موجود في الكود المنشور، وإلا الـcron بيفشل كل يوم بصمت.
  INSURANCE_MISSING="${INSURANCE_MISSING:-0}"
  if ( cd "$ROOT/backend" && "$PYTHON" manage.py help apply_due_insurance_events >/dev/null 2>&1 ); then
    echo "الأمر apply_due_insurance_events متاح."
  else
    echo "خطأ: الأمر apply_due_insurance_events غير موجود في هذا الإصدار من الكود."
    exit 1
  fi
  cd "$ROOT/backend" && "$PYTHON" manage.py run_scheduled_backups --check
  BACKUP_STATUS=$?
  if [ "$INSURANCE_MISSING" = "1" ]; then
    exit 1
  fi
  exit $BACKUP_STATUS
fi

( crontab -l 2>/dev/null | grep -v "erp-v3-backups" | grep -v "erp-v3-insurance" ; echo "$LINE" ; echo "$INSURANCE_LINE" ) | crontab -
echo "تم تثبيت cron النسخ (كل ساعة) وأحداث التأمين (يوميًا ١٢:١٥ ص). افحصه بـ: ./install-backup-scheduler.sh --check"
