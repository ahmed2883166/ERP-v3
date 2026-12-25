#!/usr/bin/env bash
# ============================================================
#  تشغيل Admrail ERP v3 على لينكس (نفس منطق Start-Admrail.cmd)
#
#  الخطوات: الترخيص، ثم .env، ثم migrate، ثم collectstatic (مرة واحدة)،
#  ثم الخادم على 127.0.0.1، ثم فتح المتصفح.
#  الخيارات:  --no-browser    لا تفتح المتصفح (للفحص الآلي)
#             --skip-migrate  لا تشغّل migrate (تشخيص فقط)
# ============================================================
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/launcher-$(date +%Y%m%d-%H%M%S).log"
NO_BROWSER=0
SKIP_MIGRATE=0
SERVER_PID=""

for arg in "$@"; do
    case "$arg" in
        --no-browser) NO_BROWSER=1 ;;
        --skip-migrate) SKIP_MIGRATE=1 ;;
        *) echo "خيار غير معروف: $arg"; exit 2 ;;
    esac
done

log() { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >>"$LOG_FILE"; }
step() { printf '\n%s\n' "$1"; log "$1"; }

fail() {
    local message="$1" hint="${2:-}"
    log "خطأ: $message"
    printf '\nخطأ: %s\n' "$message" >&2
    if [ -n "$hint" ]; then printf '%s\n' "$hint" >&2; fi
    printf '\nسجل التشغيل: %s\n' "$LOG_FILE" >&2
    exit 1
}

cleanup() {
    if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

load_env() {
    local path="$1" line key value first last
    [ -f "$path" ] || fail "ملف الإعدادات .env غير موجود بجوار ملف التشغيل." "اطلب نسخة .env من المورّد."
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        line="${line#"${line%%[![:space:]]*}"}"
        case "$line" in ''|\#*) continue ;; esac
        case "$line" in *=*) ;; *) continue ;; esac
        key="${line%%=*}"
        value="${line#*=}"
        key="$(printf '%s' "$key" | tr -d '[:space:]')"
        if [ -z "$key" ]; then continue; fi
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        if [ "${#value}" -ge 2 ]; then
            first="${value:0:1}"
            last="${value: -1}"
            if { [ "$first" = '"' ] && [ "$last" = '"' ]; } || { [ "$first" = "'" ] && [ "$last" = "'" ]; }; then
                value="${value:1:${#value}-2}"
            fi
        fi
        export "$key=$value"
    done <"$path"
    log "قراءة الإعدادات من $path"
}

machine_id() {
    if [ -r /etc/machine-id ]; then cat /etc/machine-id; else hostname; fi
}

port_free() {
    local port="$1"
    if command -v ss >/dev/null 2>&1; then
        if ss -ltn "sport = :$port" 2>/dev/null | grep -q LISTEN; then return 1; fi
        return 0
    fi
    if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then return 1; fi
    return 0
}

url_ready() {
    local url="$1"
    if command -v curl >/dev/null 2>&1; then
        curl -fsS --max-time 2 "$url" -o /dev/null 2>/dev/null
        return $?
    fi
    if command -v wget >/dev/null 2>&1; then
        wget -q -T 2 -O /dev/null "$url" 2>/dev/null
        return $?
    fi
    return 1
}

printf '\n  Admrail ERP v3\n  ----------------------------------------\n'
log "بدء التشغيل"

EXE="$ROOT/backend/erp-backend"
[ -f "$EXE" ] || fail "الخلفية المترجمة غير موجودة: backend/erp-backend" "الحزمة تُنقل كمجلد كامل."
if [ ! -x "$EXE" ]; then chmod +x "$EXE" 2>/dev/null || true; fi

load_env "$ROOT/.env"

export ENV_FILE="$ROOT/.env"
export FRONTEND_DIST="$ROOT/frontend/dist"
export ERP_STATIC_ROOT="$ROOT/static"
export ERP_MEDIA_ROOT="$ROOT/media"
export BACKUP_DIR="$ROOT/backups"
export ERP_LICENSE_FILE="$ROOT/license/license.json"
export ERP_MACHINE_ID="$(machine_id)"
export DJANGO_SETTINGS_MODULE="erp_v3.settings"
mkdir -p "$ERP_STATIC_ROOT" "$ERP_MEDIA_ROOT" "$BACKUP_DIR"
[ -d "$FRONTEND_DIST" ] || fail "مجلد الواجهة غير موجود: frontend/dist" "الحزمة تُنقل كمجلد كامل كما وصلت."
[ -n "${DATABASE_URL:-}" ] || fail "DATABASE_URL غير مضبوط في .env." "مثال: postgresql://erp:كلمةالسر@127.0.0.1:5432/erp_v3"

# الترخيص يُفحص ويُطبع ولا يمنع التشغيل: قرار أحمد (١٧ ديسمبر ٢٠٢٦) أن بيانات
# العميل لا تُحبس مقابل فلوس. ترخيص منتهٍ أو ناقص يعني وضع قراءة فقط داخل
# البرنامج، والنسخ الاحتياطي والاسترجاع يعملان. توقيف التشغيل هنا كان يحبس البيانات.
if [ "$(printf '%s' "${LICENSE_ENFORCEMENT:-on}" | tr 'A-Z' 'a-z')" = "off" ]; then
    step "فحص الترخيص متوقف (LICENSE_ENFORCEMENT=off)."
else
    step "فحص الترخيص..."
    "$EXE" license_check || step "تعذّر فحص الترخيص، والبرنامج سيفتح بوضع القراءة فقط."
fi

if [ "$SKIP_MIGRATE" -eq 0 ]; then
    step "تحديث قاعدة البيانات..."
    "$EXE" migrate --noinput || fail "تعذّر تحديث قاعدة البيانات." "تأكد أن PostgreSQL يعمل وأن DATABASE_URL صحيح."
fi

if [ ! -f "$ERP_STATIC_ROOT/admin/css/base.css" ]; then
    step "تجهيز ملفات النظام الثابتة (مرة واحدة)..."
    "$EXE" collectstatic --noinput >/dev/null || fail "تعذّر تجهيز ملفات static." "راجع صلاحيات الكتابة على مجلد الحزمة."
fi

PORT="${PORT:-8000}"
case "$PORT" in ''|*[!0-9]*) fail "PORT في .env ليس رقمًا صالحًا." "مثال: PORT=8000" ;; esac
port_free "$PORT" || fail "المنفذ $PORT مستخدم بالفعل — يبدو أن نسخة من البرنامج تعمل." "إن كان يعمل، افتح http://127.0.0.1:$PORT/ . وإلا أغلق النسخة الأخرى أو غيّر PORT في .env."

STAMP="$(date +%Y%m%d-%H%M%S)"
SERVER_LOG="$LOG_DIR/server-$STAMP.log"
step "تشغيل الخادم على http://127.0.0.1:$PORT/"
"$EXE" serve --host 127.0.0.1 --port "$PORT" >"$SERVER_LOG" 2>&1 &
SERVER_PID=$!

URL="http://127.0.0.1:$PORT/"
READY=0
for _ in $(seq 1 60); do
    kill -0 "$SERVER_PID" 2>/dev/null || break
    if url_ready "$URL"; then READY=1; break; fi
    sleep 0.8
done
if [ "$READY" -ne 1 ]; then
    printf '\nآخر سطور سجل الخادم:\n' >&2
    tail -15 "$SERVER_LOG" >&2 || true
    fail "الخادم لم يبدأ خلال 45 ثانية." "راجع السجل الكامل: $SERVER_LOG"
fi

if [ "$NO_BROWSER" -eq 0 ] && command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 &
fi

printf '\nالبرنامج يعمل الآن: %s\n' "$URL"
printf 'لا تغلق هذه النافذة أثناء العمل. لإيقاف البرنامج: Ctrl+C.\n'
printf 'سجل الخادم: %s\n\n' "$SERVER_LOG"
log "الخادم يعمل على $URL"
wait "$SERVER_PID"
