#!/usr/bin/env bash
# Usage: DATABASE_URL=<empty PostgreSQL test database> ./verify_dist.sh DIST
set -euo pipefail
: "${DATABASE_URL:?Set DATABASE_URL to a disposable PostgreSQL test database}"
dist="$(cd "${1:?Pass the path to erp_entry.dist}" && pwd -P)"
port="${PORT:-8123}"
tmp="$(mktemp -d)"
pid=''
cleanup() {
    if [[ -n "$pid" ]]; then kill "$pid" 2>&1 || true; wait "$pid" || true; fi
    rm -r "$tmp"
}
trap cleanup EXIT
export DEBUG=true SECRET_KEY=isolated-smoke-test-only ENV_FILE="$tmp/nonexistent.env"
unset PYTHONPATH
cd "$dist"
if find . -type f \( -iname '*.py' -o -iname '*.pyw' -o -iname '*.pyi' \) -print | grep -q .; then
    echo 'FAIL: readable Python files in runtime'
    exit 1
fi
./erp-backend check
./erp-backend migrate --noinput
./erp-backend migrate --check
./erp-backend collectstatic --noinput
for mode in runserver serve; do
    args=(runserver "127.0.0.1:$port" --noreload)
    if [[ "$mode" = serve ]]; then args=(serve --host 127.0.0.1 --port "$port"); fi
    ./erp-backend "${args[@]}" >"$tmp/server.log" 2>&1 &
    pid=$!
    ready=0
    for ((i=0; i<30; i++)); do
        if ! kill -0 "$pid"; then break; fi
        if curl -fsS --max-time 2 "http://127.0.0.1:$port/api/modules/activities/" -o "$tmp/activities.json" 2>"$tmp/curl.log"; then
            ready=1
            break
        fi
        sleep 1
    done
    if [[ "$ready" != 1 ]] || ! kill -0 "$pid" || ! grep -q '"code"' "$tmp/activities.json"; then cat "$tmp/server.log"; exit 1; fi
    curl -fsS --max-time 3 "http://127.0.0.1:$port/static/admin/css/base.css" -o "$tmp/admin.css"
    test -s "$tmp/admin.css"
    kill "$pid"; wait "$pid" || true; pid=''
    echo "PASS: $mode, API, admin CSS"
done
