#!/usr/bin/env bash
# تشغيل ERP-v3 على الشبكة المحلية (Linux/macOS) — Docker Compose
# الاستخدام: ./run-lan.sh
set -e
cd "$(dirname "$0")"

command -v docker >/dev/null || { echo "Docker غير مثبّت على هذا الجهاز. ثبّته أولًا: https://docs.docker.com/engine/install/"; exit 1; }
[ -f .env ] || cp .env.example .env

# عنوان IP المحلي للسيرفر
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
[ -z "$IP" ] && IP=$(ipconfig getifaddr en0 2>/dev/null || echo "localhost")

echo "بدء تشغيل ERP-v3 على الشبكة المحلية... (أول مرة تبني الصور وقد تستغرق دقائق)"
docker compose up -d --build

# انتظار جاهزية الواجهة (حتى 120 ثانية)
READY=0
for _ in $(seq 1 60); do
  if curl -fs -o /dev/null "http://localhost/api/modules/activities/"; then READY=1; break; fi
  sleep 2
done
echo ""
if [ "$READY" = 1 ]; then
  echo "النظام يعمل على الشبكة المحلية:"
  echo "  من هذا الجهاز: http://localhost/"
  echo "  من أي جهاز على نفس الشبكة: http://$IP/"
  echo "افتح الرابط في المتصفح من أي جهاز على نفس الشبكة — لا حاجة للإنترنت."
else
  echo "التشغيل بدأ لكن الواجهة لم ترد بعد — جرّب http://localhost/ بعد دقيقة،"
  echo "أو راجع السجلات: docker compose logs -f"
fi
