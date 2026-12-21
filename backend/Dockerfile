FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# أدوات PostgreSQL 19 للنسخ الاحتياطي والاستعادة (pg_dump/pg_restore).
# ملاحظة: حزمة postgresql-client من Debian أقدم من 19، وpg_dump يرفض
# العمل مع خادم أحدث منه — لذلك تُثبَّت 19 من مستودع PGDG الرسمي
# (الكود البرمجي للتوزيعة يُقرأ من /etc/os-release فيعمل مع أي إصدار).
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
 && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
      | gpg --dearmor -o /usr/share/keyrings/postgresql.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/postgresql.gpg] https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo $VERSION_CODENAME)-pgdg main" \
      > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client-19 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ /app/
# ملفات static الخاصة بلوحة الإدارة (يخدمها WhiteNoise).
# collectstatic لا يتصل بقاعدة البيانات. مفاتيح هذه العملية مؤقتة ولا
# تُحفظ كإعداد للحاوية؛ مفاتيح التشغيل الحقيقية تأتي من البيئة فقط.
RUN DEBUG=false ALLOWED_HOSTS=localhost \
    DATABASE_URL=postgres://erp:erp@localhost:5432/erp_v3 \
    CORS_ALLOWED_ORIGINS=http://localhost \
    SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(50))')" \
    FIELD_ENCRYPTION_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" \
    python manage.py collectstatic --noinput

EXPOSE 8000
CMD ["gunicorn", "-c", "gunicorn.conf.py", "erp_v3.wsgi:application"]
