#!/usr/bin/env bash
# إيقاف ERP-v3 على الشبكة المحلية (Linux/macOS) — يوقف الحاويات ويبقي البيانات
# الاستخدام: ./stop-lan.sh
set -e
cd "$(dirname "$0")"
docker compose down
echo "تم إيقاف النظام. البيانات محفوظة (volume pgdata) وستعود عند التشغيل مجددًا."
