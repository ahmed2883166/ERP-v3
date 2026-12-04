"""
إعدادات مشروع ERP-v3 — نظام محاسبي موديولار على نمط أودو.

الإعدادات من متغيرات البيئة:
  SECRET_KEY    المفتاح السري (إلزامي في الإنتاج)
  DEBUG         true/false (الافتراضي true للتطوير)
  DATABASE_URL  مثال: postgres://user:pass@localhost:5432/erp_v3
                إلزامي — قاعدة البيانات PostgreSQL 19 فقط، بلا بديل.
  ALLOWED_HOSTS قائمة مفصولة بفواصل (الافتراضي: *)
  CORS_ALLOWED_ORIGINS قائمة مفصولة بفواصل (الافتراضي: السماح للكل في التطوير)
"""
import os
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# مسار backend على sys.path حتى تُستورَد تطبيقات المشروع بالاسم.
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# قائمة الموديولات — المصدر الوحيد لها modules/registry.py؛
# إضافة موديول جديد = تطبيق + سطر في MODULE_APPS، بلا أي تعديل هنا.
from modules.registry import MODULE_APPS  # noqa: E402

SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = os.environ.get("DEBUG", "true").lower() in ("1", "true", "yes")

# مفتاح تشفير الحقول الحساسة عند التخزين (الرقم القومي / الحساب البنكي
# للموظفين — Fernet). يُضبط من البيئة في الإنتاج؛ وإن لم يُضبط يُشتق
# من SECRET_KEY كبديل للتطوير فقط (انظر core/fields.py).
FIELD_ENCRYPTION_KEY = os.environ.get("FIELD_ENCRYPTION_KEY", "")

# في الإنتاج (DEBUG=false) لا يُقبل المفتاح الافتراضي أبدًا.
if not DEBUG and SECRET_KEY == "dev-only-insecure-key-change-me":
    raise ImproperlyConfigured(
        "SECRET_KEY يجب ضبطه في البيئة عند DEBUG=false (انظر .env.example)."
    )

DOMAIN = os.environ.get("DOMAIN", "").strip()

_allowed = os.environ.get("ALLOWED_HOSTS", "").strip()
if _allowed:
    ALLOWED_HOSTS = [h.strip() for h in _allowed.split(",") if h.strip()]
elif DEBUG:
    ALLOWED_HOSTS = ["*"]
elif DOMAIN:
    ALLOWED_HOSTS = [DOMAIN]
else:
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS أو DOMAIN يجب ضبط أحدهما عند DEBUG=false."
    )

# CSRF من النطاق (لازم للوحة الإدارة عبر HTTPS خلف Caddy)
_csrf = os.environ.get("CSRF_TRUSTED_ORIGINS", "").strip()
CSRF_TRUSTED_ORIGINS = [o.strip() for o in _csrf.split(",") if o.strip()]
if DOMAIN and f"https://{DOMAIN}" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append(f"https://{DOMAIN}")

# خلف Caddy (ينهي TLS) — أخبر Django أن الطلب الأصلي https
if os.environ.get("TRUST_PROXY", "").lower() in ("1", "true", "yes"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    # تطبيقات النظام — من سجل الموديولات (أي موديول جديد يُضاف هناك فقط).
    *MODULE_APPS,
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "erp_v3.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "erp_v3.wsgi.application"
ASGI_APPLICATION = "erp_v3.asgi.application"

# قاعدة البيانات: PostgreSQL 19 فقط — لا بديل ولا مسار احتياطي.
# DATABASE_URL إلزامي في كل الأوضاع (تطوير / شبكة محلية / سحابة / اختبارات)؛
# بدونه يفشل التشغيل فورًا بخطأ واضح بدل الصمت على قاعدة أخرى.
_database_url = os.environ.get("DATABASE_URL", "").strip()
if not _database_url:
    raise ImproperlyConfigured(
        "DATABASE_URL غير مضبوط — قاعدة البيانات PostgreSQL 19 إلزامية. "
        "اضبطها في .env (انظر .env.example)؛ وفي Docker تُضبط تلقائيًا "
        "من متغيرات POSTGRES_* عبر خدمة db."
    )
_database_config = dj_database_url.parse(_database_url, conn_max_age=600)
if _database_config.get("ENGINE") != "django.db.backends.postgresql":
    raise ImproperlyConfigured(
        "DATABASE_URL يجب أن يشير إلى PostgreSQL — لا يُقبل أي محرك قواعد "
        "بيانات آخر."
    )
DATABASES = {"default": _database_config}

AUTH_USER_MODEL = "core.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ar"
TIME_ZONE = "Africa/Cairo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# ملفات المرفقات (الحزمة ب): تُرفع عبر API فقط وتُنزَّل بقيد نطاق
# الشركة — لا روابط مباشرة تحت /media/ للوثائق.
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# مجلد النسخ الاحتياطية التلقائية (قبل التصفير) — يُضبط من BACKUP_DIR،
# والافتراضي backend/backups/. في Docker يُفضَّل ربطه بمجلد دائم
# (انظر docker-compose.yml: مجلد backups).
BACKUP_DIR = os.environ.get("BACKUP_DIR", "") or (BASE_DIR / "backups")
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "permissions.permissions.ModulePermission",
    ],
    # أخطاء تحقق Django (full_clean / save) تصل للعميل كـ 400 لا 500.
    "EXCEPTION_HANDLER": "core.exceptions.erp_exception_handler",
}

# CORS — في التطوير نسمح للكل؛ في الإنتاج اضبط CORS_ALLOWED_ORIGINS.
_cors_origins = os.environ.get("CORS_ALLOWED_ORIGINS", "")
if _cors_origins:
    CORS_ALLOWED_ORIGINS = [o.strip() for o in _cors_origins.split(",") if o.strip()]
else:
    CORS_ALLOW_ALL_ORIGINS = True

# عملة النظام الافتراضية
DEFAULT_CURRENCY_CODE = os.environ.get("DEFAULT_CURRENCY_CODE", "EGP")

# رفع الملفات — حد 12MB ليتسع لملفات Excel حتى 10MB (الافتراضي 2.5MB).
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
