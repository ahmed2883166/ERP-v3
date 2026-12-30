#!/usr/bin/env bash
# تثبيت/فحص مهام المجدول على لينكس (cron).
#
# ثلاث مهام مستقلة، كل واحدة على أمر Django لوحدها — عشان فشل أو إيقاف واحدة
# ما يوقفش التانية:
#   * erp-v3-backups            ← run_scheduled_backups          فحص كل ساعة
#   * erp-v3-service-invoices   ← generate_due_service_invoices  يومي ٣:٠٠ ص
#   * erp-v3-insurance-events   ← apply_due_insurance_events     يومي ٣:٣٠ ص (لو الأمر موجود)
#
# سطر النسخ ساعي لأنه فحص واستحقاق مش نسخة كل ساعة: النسخ المستحقة بتتنفّذ
# (اليومية ٢:٠٠ ص افتراضيًا)، والفشل بيتعاد بعد ساعة.
#
# وجود الأمر بيتأكد منه بـ manage.py help (مش وجود الملف بس)، وأمر مش موجود
# ما بيتسجّلش ليه سطر. كل سطر بيتضاف لوحده: تعذّر سطر ما يمنعش الباقي.
#
# --check بيقيس الحالة الفعلية: الأمر موجود وبيتحمّل، السطر موجود، وكمان صحة
# جدول النسخ نفسه (متأخر/فاشل/مفيش جدول مفعّل) — كود الخروج بيترجع مش بيتبلع.
# --check بيخرج 1 لو فيه أي مشكلة.
#
#   ./install-backup-scheduler.sh           # تثبيت سطور cron
#   ./install-backup-scheduler.sh --check   # فحص فقط
set -uo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"
BACKEND="$ROOT/backend"

# المسارات مقتبسة بـ%q: مسار فيه مسافة كان يكسر سطر cron صامتًا فلا
# تعمل النسخ أبدًا (بند ٣٦). السجل داخل مجلد البرنامج لا /var/log:
# مستخدم عادي لا يكتب هناك، فكان السطر يفشل قبل تشغيل الأمر أصلًا؛
# ولو تعذّر إنشاء مجلد السجل يُستخدم /tmp بدل سطر لا يعمل أبدًا.
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR" 2>/dev/null || LOG_DIR="/tmp"
Q_BACKEND="$(printf '%q' "$BACKEND")"
Q_PYTHON="$(printf '%q' "$PYTHON")"
Q_LOG_DIR="$(printf '%q' "$LOG_DIR")"
LINE_BACKUP="0 * * * * cd $Q_BACKEND && $Q_PYTHON manage.py run_scheduled_backups >> $Q_LOG_DIR/erp-v3-backup.log 2>&1 # erp-v3-backups"
LINE_INVOICES="0 3 * * * cd $Q_BACKEND && $Q_PYTHON manage.py generate_due_service_invoices >> $Q_LOG_DIR/erp-v3-invoices.log 2>&1 # erp-v3-service-invoices"
LINE_INSURANCE="30 3 * * * cd $Q_BACKEND && $Q_PYTHON manage.py apply_due_insurance_events >> $Q_LOG_DIR/erp-v3-insurance.log 2>&1 # erp-v3-insurance-events"
# الأحد ٤:٠٠ ص — نفس جدول مهمة ويندوز «ERP-v3 Restore Trial».
LINE_RESTORE="0 4 * * 0 cd $Q_BACKEND && $Q_PYTHON manage.py restore_trial >> $Q_LOG_DIR/erp-v3-restore-trial.log 2>&1 # erp-v3-restore-trial"

NAMES=("فحص النسخ" "فواتير الخدمات المستحقة" "أحداث التأمين المستحقة" "تجربة الاستعادة")
TAGS=(erp-v3-backups erp-v3-service-invoices erp-v3-insurance-events erp-v3-restore-trial)
COMMANDS=(run_scheduled_backups generate_due_service_invoices apply_due_insurance_events restore_trial)
LINES=("$LINE_BACKUP" "$LINE_INVOICES" "$LINE_INSURANCE" "$LINE_RESTORE")
REQUIRED=(1 1 0 0)

command_state() {
  # حالة أمر Django: ok / missing / "broken: <سبب>".
  # المسار لازم يكون تحت commands/ مباشرة (foo.py أو foo/__init__.py) — مش مجلد فرعي.
  # وبعدين الفحص الحقيقي: manage.py help <command>.
  local cmd="$1" found out
  found="$(find "$BACKEND" -type f \( -path "*/management/commands/$cmd.py" -o -path "*/management/commands/$cmd/__init__.py" \) -print -quit 2>/dev/null)"
  if [ -z "$found" ]; then
    echo "missing"
    return
  fi
  if out="$(cd "$BACKEND" && "$PYTHON" manage.py help "$cmd" 2>&1)"; then
    echo "ok"
  elif printf '%s' "$out" | grep -q 'Unknown command'; then
    echo "missing"
  else
    echo "broken: $(printf '%s' "$out" | grep -v '^[[:space:]]*$' | tail -n 1)"
  fi
}

tag_present() {
  crontab -l 2>/dev/null | grep -q -- "$1"
}

if [ "${1:-}" = "--check" ]; then
  missing=0
  for i in 0 1 2 3; do
    name="${NAMES[$i]}"
    tag="${TAGS[$i]}"
    cmd="${COMMANDS[$i]}"
    req="${REQUIRED[$i]}"
    state="$(command_state "$cmd")"
    if [ "$state" = "missing" ]; then
      if [ "$req" = "1" ]; then
        echo "✗ $name: الأمر $cmd مش موجود في الحزمة — أعد بناء الحزمة."
        missing=1
      else
        echo "تخطي $name: الأمر $cmd لسه مش في الحزمة (بيتضاف في تحديث جاي)."
      fi
      continue
    fi
    case "$state" in
      broken:*) echo "✗ $name: الأمر $cmd ملفه موجود بس مش بيتحمّل — ${state#broken: }"; missing=1 ;;
    esac
    if tag_present "$tag"; then
      echo "✓ $name: سطر cron '$tag' موجود."
    else
      echo "✗ $name: سطر cron '$tag' غير موجود — شغّل هذا السكربت بدون --check لتثبيته."
      missing=1
    fi
  done
  # صحة جدول النسخ نفسه — كود الخروج بيتحسب، مش بيتبلع
  if out="$(cd "$BACKEND" && "$PYTHON" manage.py run_scheduled_backups --check 2>&1)"; then
    echo "✓ جدول النسخ: الفحص تمام."
  else
    code=$?
    [ -n "$out" ] && printf '%s\n' "$out"
    echo "✗ جدول النسخ: الفحص رجع كود $code — الجدول متوقف أو متأخر أو مش مفعّل."
    missing=1
  fi
  exit "$missing"
fi

# نحافظ على أي سطر تاني في الـcrontab، ونستبدل سطورنا بس
KEEP="$(crontab -l 2>/dev/null | grep -v -e 'erp-v3-backups' -e 'erp-v3-service-invoices' -e 'erp-v3-insurance-events' || true)"
NEW="$KEEP"
failed=0
installed_count=0
installed_names=""
for i in 0 1 2 3; do
  name="${NAMES[$i]}"
  cmd="${COMMANDS[$i]}"
  req="${REQUIRED[$i]}"
  state="$(command_state "$cmd")"
  if [ "$state" = "missing" ]; then
    if [ "$req" = "1" ]; then
      echo "⚠ $name: الأمر $cmd مش موجود في الحزمة — سطره مش هيتسجّل. أعد بناء الحزمة." >&2
      failed=1
    else
      echo "تخطي $name: الأمر $cmd لسه مش في الحزمة (بيتضاف في تحديث جاي) — هيتسجّل في أول تشغيل بعد التحديث." >&2
    fi
    continue
  fi
  case "$state" in
    broken:*)
      if [ "$req" = "1" ]; then
        # أمر إجباري مكسور = فشل تثبيت، والسطر مش هيتسجّل: أمر بيرمي كل ليلة
        # بيضيف ضجيج وفشل متكرر فوق المشكلة الأصلية
        echo "⚠ $name: الأمر $cmd ملفه موجود بس مش بيتحمّل (${state#broken: }) — فشل تثبيت: أمر إجباري مش بيتحمّل، وسطره مش هيتسجّل." >&2
        failed=1
        continue
      fi
      echo "⚠ $name: الأمر $cmd ملفه موجود بس مش بيتحمّل (${state#broken: }) — هنسجّله برضه، بس راجع الحزمة." >&2
      ;;
  esac
  if [ -z "$NEW" ]; then
    NEW="${LINES[$i]}"
  else
    NEW="$NEW"$'\n'"${LINES[$i]}"
  fi
  installed_count=$((installed_count + 1))
  installed_names="${installed_names:+$installed_names، }${NAMES[$i]}"
done

if [ "$installed_count" -eq 0 ]; then
  echo "✗ مفيش أي سطر اتسجّل — الـcrontab زي ما هو." >&2
  exit 1
fi
if ! printf '%s\n' "$NEW" | crontab -; then
  echo "✗ تعذّر تحديث الـcrontab — المهام مش متظبطة." >&2
  exit 1
fi

# نطبع اللي اتسجّل فعلاً بس — مفيش ادعاء بمهمة اتخطّت
echo "تم تثبيت: $installed_names."
echo "افحصها بـ: ./install-backup-scheduler.sh --check"
exit "$failed"
