#!/usr/bin/env bash
# تشغيل ERP-v3 على الشبكة المحلية (Linux/macOS) — Docker Compose
# الاستخدام: ./run-lan.sh
set -e
cd "$(dirname "$0")"

command -v docker >/dev/null || { echo "Docker غير مثبّت على هذا الجهاز. ثبّته أولًا: https://docs.docker.com/engine/install/"; exit 1; }
if [ ! -f .env ]; then
  (umask 077; cp .env.example .env)
  echo "اتعمل ملف .env. اضبط كلمة سر PostgreSQL والمفاتيح وإعدادات LAN فيه، ثم شغّل السكربت تاني."
  exit 1
fi

echo "بدء تشغيل ERP-v3 على الشبكة المحلية... (أول مرة تبني الصور وقد تستغرق دقائق)"
docker compose up -d --build

# انتظار جاهزية الواجهة (حتى 120 ثانية)
READY=0
for _ in $(seq 1 60); do
  if docker compose exec -T web wget -q --spider http://127.0.0.1/api/modules/activities/; then READY=1; break; fi
  sleep 2
done
echo ""
if [ "$READY" = 1 ]; then
  echo "النظام يعمل على الشبكة المحلية:"
  echo "  العنوان الافتراضي عند الربط المحلي: http://localhost/"
  echo "  لأجهزة الشبكة: استخدم العنوان المسموح به في LAN_ALLOWED_HOSTS بعد ضبط LAN_WEB_BIND في .env."
else
  echo "التشغيل بدأ لكن الواجهة لم ترد بعد — جرّب http://localhost/ بعد دقيقة،"
  echo "أو راجع السجلات: docker compose logs -f"
fi
