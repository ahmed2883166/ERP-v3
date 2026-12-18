#!/usr/bin/env bash
# تثبيت/فحص مهام المجدول على لينكس (cron).
#
# مهمتين مستقلتين على الأقل، كل واحدة على أمر Django لوحدها — عشان فشل أو إيقاف
# واحدة ما يوقفش التانية:
#   * erp-v3-backups            ← run_scheduled_backups          فحص كل ساعة
#   * erp-v3-service-invoices   ← generate_due_service_invoices  يومي ٣:٠٠ ص
#   * erp-v3-insurance-events   ← apply_due_insurance_events     يومي ٣:٣٠ ص (لو الأمر موجود)
#
# سطر النسخ ساعي لأنه فحص واستحقاق مش نسخة كل ساعة: النسخ المستحقة بتتنفّذ
# (اليومية ٢:٠٠ ص افتراضيًا)، والفشل بيتعاد بعد ساعة.
#
#   ./install-backup-scheduler.sh           # تثبيت سطور cron
#   ./install-backup-scheduler.sh --check   # فحص فقط
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"
BACKEND="$ROOT/backend"

LINE_BACKUP="0 * * * * cd $BACKEND && $PYTHON manage.py run_scheduled_backups >> /var/log/erp-v3-backup.log 2>&1 # erp-v3-backups"
LINE_INVOICES="0 3 * * * cd $BACKEND && $PYTHON manage.py generate_due_service_invoices >> /var/log/erp-v3-invoices.log 2>&1 # erp-v3-service-invoices"
LINE_INSURANCE="30 3 * * * cd $BACKEND && $PYTHON manage.py apply_due_insurance_events >> /var/log/erp-v3-insurance.log 2>&1 # erp-v3-insurance-events"

command_exists() {
  # هل أمر Django ده موجود في الحزمة؟ (ملف تحت management/commands)
  [ -n "$(find "$BACKEND" -type f -name "$1.py" -path '*/management/commands/*' -print -quit 2>/dev/null)" ]
}

if [ "${1:-}" = "--check" ]; then
  missing=0
  for tag in erp-v3-backups erp-v3-service-invoices; do
    if ! crontab -l 2>/dev/null | grep -q "$tag"; then
      echo "سطر cron '$tag' غير موجود — شغّل هذا السكربت بدون --check لتثبيته."
      missing=1
    else
      echo "سطر cron '$tag' موجود."
    fi
  done
  if command_exists apply_due_insurance_events; then
    if ! crontab -l 2>/dev/null | grep -q "erp-v3-insurance-events"; then
      echo "سطر cron 'erp-v3-insurance-events' غير موجود — شغّل هذا السكربت بدون --check لتثبيته."
      missing=1
    else
      echo "سطر cron 'erp-v3-insurance-events' موجود."
    fi
  else
    echo "تخطي 'erp-v3-insurance-events': الأمر apply_due_insurance_events لسه مش في الحزمة (بيتضاف في تحديث جاي)."
  fi
  cd "$BACKEND" && "$PYTHON" manage.py run_scheduled_backups --check || true
  exit $missing
fi

# نحافظ على أي سطر تاني في الـcrontab، ونستبدل سطورنا بس
KEEP="$(crontab -l 2>/dev/null | grep -v -e 'erp-v3-backups' -e 'erp-v3-service-invoices' -e 'erp-v3-insurance-events' || true)"
{
  [ -n "$KEEP" ] && echo "$KEEP"
  echo "$LINE_BACKUP"
  echo "$LINE_INVOICES"
  if command_exists apply_due_insurance_events; then
    echo "$LINE_INSURANCE"
  else
    echo "تخطي 'erp-v3-insurance-events': الأمر apply_due_insurance_events لسه مش في الحزمة (بيتضاف في تحديث جاي) — هيتسجّل في أول تشغيل بعد التحديث." >&2
  fi
} | crontab -

echo "تم تثبيت مهام المجدول: فحص النسخ كل ساعة، وفواتير الخدمات المستحقة يومي ٣:٠٠ ص."
if command_exists apply_due_insurance_events; then
  echo "وأحداث التأمين المستحقة يومي ٣:٣٠ ص."
fi
echo "افحصها بـ: ./install-backup-scheduler.sh --check"
