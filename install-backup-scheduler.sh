#!/usr/bin/env bash
# تثبيت/فحص مجدول النسخ الاحتياطي على لينكس (cron يومي ٢:٠٠ ص).
#   ./install-backup-scheduler.sh           # تثبيت سطر cron
#   ./install-backup-scheduler.sh --check   # فحص فقط
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"
LINE="0 2 * * * cd $ROOT/backend && $PYTHON manage.py run_scheduled_backups >> /var/log/erp-v3-backup.log 2>&1 # erp-v3-backups"

if [ "${1:-}" = "--check" ]; then
  if ! crontab -l 2>/dev/null | grep -q "erp-v3-backups"; then
    echo "سطر cron غير موجود — شغّل هذا السكربت بدون --check لتثبيته."
    exit 1
  fi
  echo "سطر cron موجود."
  cd "$ROOT/backend" && "$PYTHON" manage.py run_scheduled_backups --check
  exit $?
fi

( crontab -l 2>/dev/null | grep -v "erp-v3-backups" ; echo "$LINE" ) | crontab -
echo "تم تثبيت cron النسخ (يومي ٢:٠٠ ص). افحصه بـ: ./install-backup-scheduler.sh --check"
