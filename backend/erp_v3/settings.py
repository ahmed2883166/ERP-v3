"""
إعدادات مشروع ERP-v3 — نظام محاسبي موديولار على نمط أودو.

الإعدادات من متغيرات البيئة:
  SECRET_KEY    المفتاح السري (إلزامي في الإنتاج)
  DEBUG         true/false (الافتراضي false — التطوير يضبط true)
  DATABASE_URL  مثال: postgres://user:pass@localhost:5432/erp_v3
                إلزامي — قاعدة البيانات PostgreSQL 19 فقط، بلا بديل.
  ALLOWED_HOSTS قائمة مفصولة بفواصل (الافتراضي: *)
  CORS_ALLOWED_ORIGINS قائمة مفصولة بفواصل (إلزامية صريحة في الإنتاج؛
                        السماح للكل في DEBUG فقط)
  TRUSTED_PROXY_IPS     IPs/CIDRs للبروكسيات الموثوقة (لقراءة X-Forwarded-For)
"""

import os
import sys
from pathlib import Path

import dj_database_url
from corsheaders.defaults import default_headers
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# مسار backend على sys.path حتى تُستورَد تطبيقات المشروع بالاسم.
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def _load_env_file(path):
    """تحميل متغيرات `.env` في `os.environ` — البيئة تسبق الملف دائمًا.

    قراءة يدوية بلا أي مكتبة إضافية: سطر `KEY=VALUE`، ويُتجاهل الفراغ
    والتعليقات (`#`) وأي سطر بلا `=`. القيم بين علامتي تنصيص تُفكّ،
    والتعليق في نهاية سطر غير مُقتبس يُقطع. `setdefault` هي القاعدة:
    متغير موجود في البيئة (Docker، CI، أو `export` في الشل) لا يُستبدل
    بقيمة الملف — فالملف افتراضي للجهاز المحلي لا سيّد عليه.
    """
    try:
        # utf-8-sig: عميل يحفظ .env من Notepad كـ«UTF-8 with BOM» كان أول
        # مفتاح يستلم البايت الزائد فيصير اسمه غير معروف ويُبلَّغ أن
        # DATABASE_URL مفقود وهو موجود. utf-8-sig يقرأ الحالتين.
        raw = path.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        os.environ.setdefault(key, value)


# ملف البيئة: جذر المشروع `.env` افتراضيًا، ويمكن تغييره بـ`ENV_FILE`
# (اختبارات، أو نشر يحتفظ بالملف خارج الشجرة).
ENV_FILE = Path(os.environ.get("ENV_FILE") or (BASE_DIR.parent / ".env"))
_load_env_file(ENV_FILE)

# مجلد أدوات PostgreSQL (bin): تضبطه حزمة العميل، فتصبح pg_dump وpg_restore
# متاحة لـbackup/services.py (shutil.which) بلا تعديل PATH على مستوى ويندوز.
# غير مضبوط = لا تغيير. انظر core/client_settings.py.
from core.client_settings import prepend_pg_bin, secure_cookies_enabled  # noqa: E402

prepend_pg_bin(os.environ)

# قائمة الموديولات — المصدر الوحيد لها modules/registry.py؛
# إضافة موديول جديد = تطبيق + سطر في MODULE_APPS، بلا أي تعديل هنا.
from modules.registry import MODULE_APPS  # noqa: E402

# علامة التست: `manage.py test` كما هي، أو تشغيل أدوات الاختبار (مصفوفة
# السيناريوهات) التي تعلن نفسها صراحةً بـ`DJANGO_TESTING=1` — **بشرط** أن
# تكون قاعدة البيانات قاعدة تست (`test_`). الشرط الثاني هو ما يمنع أي
# تسريب إلى الإنتاج: حتى لو ضُبط المتغيّر هناك، القاعدة ليست test_ فيبقى
# فحص الترخيص مقفولًا. لا يُقرأ من قاعدة البيانات ولا من أي header.
_db_name_hint = (os.environ.get("DATABASE_URL") or "").rsplit("/", 1)[-1].split("?")[0]
_TESTING = sys.argv[1:2] == ["test"] or (os.environ.get("DJANGO_TESTING") == "1" and _db_name_hint.startswith("test_"))
# مكشوف باسم عام لأن مواضع أخرى (بوابة الترخيص) تحتاجه: الاختبارات تعمل
# بـDEBUG=false، فبلا هذا العلم كان الوسيط سيحجب كل طلب في الاختبارات.
TESTING = _TESTING

# DEBUG افتراضيًا false (الإنتاج آمن بالتقصير)؛ التطوير يضبط
# DEBUG=true صراحة في .env. أثناء الاختبارات يُعامل كتطوير.
DEBUG = os.environ.get("DEBUG", "false").lower() in ("1", "true", "yes")

# مفتاح تشفير الحقول الحساسة عند التخزين (الرقم القومي / الحساب البنكي
# للموظفين — Fernet). يُضبط من البيئة في الإنتاج. وإن لم يُضبط يُقرأ من
# ملف مفتاح محفوظ مع النسخ الاحتياطية، ويُولَّد مرة واحدة فقط إن لم يوجد
# أي منهما (انظر core/encryption_key.py). التوليد الجديد فوق قاعدة قائمة
# يجعل الحقول المشفرة غير قابلة للفك، فالحفظ والتسليم مع النسخة ضرورة.
_FIELD_KEY_ENV = os.environ.get("FIELD_ENCRYPTION_KEY", "")
FIELD_ENCRYPTION_KEY = _FIELD_KEY_ENV
FIELD_ENCRYPTION_KEY_FILE = os.environ.get("FIELD_ENCRYPTION_KEY_FILE", "").strip()

from core.startup import assert_field_encryption_key  # noqa: E402

# المفتاح السري: لا قيمة افتراضية في الإنتاج أبدًا. في التطوير
# (DEBUG=true) أو أثناء الاختبارات يُستخدم مفتاح تطوير معروف؛ أما
# في الإنتاج (DEBUG=false) فغيابه — أو بقاء قيمة نائبة معروفة — خطأ فوري.
_KNOWN_PLACEHOLDER_KEYS = {
    "dev-only-insecure-key-change-me",
    "change-me-to-a-long-random-secret",
}
SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
if not SECRET_KEY:
    if DEBUG or _TESTING:
        SECRET_KEY = "dev-only-insecure-key-change-me"
    else:
        raise ImproperlyConfigured("SECRET_KEY يجب ضبطه في البيئة عند DEBUG=false (انظر .env.example).")
if not DEBUG and not _TESTING and SECRET_KEY in _KNOWN_PLACEHOLDER_KEYS:
    raise ImproperlyConfigured(
        "SECRET_KEY يحمل قيمة افتراضية معروفة — غيّرها بقيمة عشوائية طويلة في الإنتاج (انظر .env.example)."
    )

DOMAIN = os.environ.get("DOMAIN", "").strip()

_allowed = os.environ.get("ALLOWED_HOSTS", "").strip()
if _allowed:
    ALLOWED_HOSTS = [h.strip() for h in _allowed.split(",") if h.strip()]
elif DEBUG or _TESTING:
    ALLOWED_HOSTS = ["*"]
elif DOMAIN:
    ALLOWED_HOSTS = [DOMAIN]
else:
    raise ImproperlyConfigured("ALLOWED_HOSTS أو DOMAIN يجب ضبط أحدهما عند DEBUG=false.")

# CSRF من النطاق (لازم للوحة الإدارة عبر HTTPS خلف Caddy)
_csrf = os.environ.get("CSRF_TRUSTED_ORIGINS", "").strip()
CSRF_TRUSTED_ORIGINS = [o.strip() for o in _csrf.split(",") if o.strip()]
if DOMAIN and f"https://{DOMAIN}" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append(f"https://{DOMAIN}")

# خلف Caddy (ينهي TLS) — أخبر Django أن الطلب الأصلي https
_TRUST_PROXY = os.environ.get("TRUST_PROXY", "").lower() in ("1", "true", "yes")
if _TRUST_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True

# بروكسيات موثوقة صراحة (IP أو CIDR، مفصولة بفواصل): لا يُقرأ
# X-Forwarded-For لاستخراج IP العميل إلا إذا كان REMOTE_ADDR واحدًا
# منها — وإلا يستطيع أي عميل تزوير الترويسة وتجاوز حدود المعدل.
TRUSTED_PROXY_IPS = [p.strip() for p in os.environ.get("TRUSTED_PROXY_IPS", "").split(",") if p.strip()]

# سياسة الإحالة: لا يُرسَل عنوان الصفحة إلى أي موقع خارجي. صفحات الحساب
# (استعادة كلمة المرور، تأكيد البريد) تحمل رموزًا في جزء الـfragment أو في
# جسم الطلب، وهذه السياسة تغلق آخر مسار لتسريبها عبر Referer.
SECURE_REFERRER_POLICY = "no-referrer"

# --- أمان النقل — مسار الإنتاج فقط (مراجعة أمان SEC-05) ---
# تُفعَّل هذه الإعدادات فقط عندما يكون DEBUG=false وليس تشغيل اختبارات:
#   * DEBUG=true (تطوير محلي / شبكة محلية على HTTP) لا يمسّه شيء هنا.
#   * الاختبارات (manage.py test) لا تمسّها أيضًا، فلا يكسرها توجيه HTTPS.
# الكوكيز Secure: لا تُرسَل جلسة ولا CSRF عبر HTTP في الإنتاج.
# HSTS: سنة كاملة بلا includeSubDomains ولا preload — قيد على النطاق نفسه
# فقط، فلا يُلزم نطاقات فرعية لم تُختبر (قرار مقصود).
# SECURE_SSL_REDIRECT: يُفعَّل فقط حين يعرف Django أنه خلف بروكسي HTTPS
# (TRUST_PROXY، وهو مضبوط في docker-compose.cloud.yml)؛ وإلا دار كل طلب
# على نفسه في حلقة توجيه على نشر HTTP بلا TLS. يمكن ضبطه صراحة من البيئة
# إن كان TLS يُنهى داخل التطبيق نفسه.
if not DEBUG and not _TESTING:
    # SECURE_COOKIES=false يسمح بتشغيل HTTP داخل شبكة مكتب (حزمة العميل):
    # الكوكيز تسافر نصًّا صريحًا حينها، وهذا ثمن مقصود ومسجّل، ولا بديل له
    # بلا شهادة TLS. غير مضبوط = السلوك القديم (Secure دائمًا في الإنتاج).
    _secure_cookies = secure_cookies_enabled(os.environ.get("SECURE_COOKIES"), debug=DEBUG, testing=_TESTING)
    SESSION_COOKIE_SECURE = _secure_cookies
    CSRF_COOKIE_SECURE = _secure_cookies
    SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", str(365 * 24 * 60 * 60)))
    _ssl_redirect = os.environ.get("SECURE_SSL_REDIRECT", "true" if _TRUST_PROXY else "false")
    SECURE_SSL_REDIRECT = _ssl_redirect.strip().lower() in ("1", "true", "yes")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # قيد استبعاد على مدى التواريخ (فترات الخدمة) يحتاج هذا التطبيق.
    "django.contrib.postgres",
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    # تطبيقات النظام — من سجل الموديولات (أي موديول جديد يُضاف هناك فقط).
    *MODULE_APPS,
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # بوابة الترخيص: أول وسيط بعد الأمان، فكل طلب يُفحص قبل الجلسة وقاعدة
    # البيانات وأي شاشة (core/license_gate.py). تُتخطى في التطوير والاختبارات.
    "core.license_gate.LicenseGateMiddleware",
    # CSP في وضع Report-Only: يوثّق الموارد المخالفة بلا حجب (قرار 2026-12-10).
    "core.privacy_headers.ContentSecurityPolicyReportOnlyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # بوابة كتابة أثناء الاستعادة/التصفير: كتابة لحظة تبديل القاعدة
    # تُرفض 503 بدل أن ينهي التبديل اتصالها وتضيع (backup/middleware.py).
    "backup.middleware.MaintenanceWriteGateMiddleware",
    # تأكيد صريح لترحيل يُنزل رصيد الخزينة تحت الصفر (ترويسة الطلب).
    "core.confirmations.NegativeTreasuryConfirmationMiddleware",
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
# كلمة السر الخام من متغير مستقل تتجاوز ما حُلَّل من الرابط: كلمة سر فيها
# محرف خاص (@ : / ? # %) تقطع DATABASE_URL عند أول @ فيقرأ التحليل كلمة
# مرور مبتورة ويفشل الاتصال بخطأ مصادقة لا يشرح السبب.
_raw_db_password = os.environ.get("POSTGRES_PASSWORD") or os.environ.get("DB_PASSWORD") or ""
if _raw_db_password:
    _database_config["PASSWORD"] = _raw_db_password
# مهلة اتصال قصيرة (نفس قيمة PGCONNECT_TIMEOUT في النسخ الاحتياطي): قاعدة مش
# متاحة تفشل برسالة واضحة في ثوانٍ بدل ما يعلّق الإقلاع/الفحص دقائق. لا يمس
# مهلة تنفيذ الاستعلام — الاستعلام الطويل ليس خطأ في حد ذاته.
_db_options = dict(_database_config.get("OPTIONS") or {})
_db_options.setdefault("connect_timeout", 15)
_database_config["OPTIONS"] = _db_options
# كل طلب API في معاملة واحدة: العملية المالية/الإدارية وسجل تدقيقها
# يثبتان معًا أو يتراجعان معًا، فلا تنجح عملية إذا فشل حفظ سجلها.
# الاستثناءات المعلنة صراحة في backup/views (تنزيل/استعادة) لأنها
# عمليات ملفات/تبديل قاعدة لا يمكن أن تعيش داخل معاملة الطلب.
_database_config["ATOMIC_REQUESTS"] = True
if _database_config.get("ENGINE") != "django.db.backends.postgresql":
    raise ImproperlyConfigured("DATABASE_URL يجب أن يشير إلى PostgreSQL — لا يُقبل أي محرك قواعد بيانات آخر.")
if os.environ.get("ERP_DOCKER_LAN") == "true":
    if DEBUG or "*" in ALLOWED_HOSTS:
        raise ImproperlyConfigured("تشغيل Docker LAN لا يسمح بـ DEBUG أو بالنجمة في LAN_ALLOWED_HOSTS.")
    if _database_config.get("PASSWORD") in (None, "", "erp-secret"):
        raise ImproperlyConfigured("غيّر كلمة سر PostgreSQL الافتراضية قبل تشغيل Docker LAN.")
DATABASES = {"default": _database_config}

# اختبارات متوازية: استثناء التطبيقات المزروعة عبر post_migrate من
# تسلسل قاعدة اختبار TransactionTestCase — وإلا يتصادم إعادة إنشاء
# صفوفها المزروعة بعد تفريغ مثبَّط (serialized_rollback) مع صفوف
# اللقطة على قيد فريد فيصطدم التشغيل المتوازي بـ UniqueViolation
# في deserialize_db_from_string. الآلية: تفريغ صنف عادي يُعيد إطلاق
# post_migrate فيعيد بذر الصفوف بمفاتيح جديدة، ثم تفريغ صنف
# serialized_rollback يمنع post_migrate، فيحاول التفريغ التالي
# إدراج صف اللقطة (مفتاح قديم) بينما يعيش صف بالكود نفسه (مفتاح
# جديد) — contenttypes (إنشاء كسول)، auth (الأذونات تشير إلى مفاتيح
# أنواع المحتوى فلا يُستثنى أحدهما وحده)، modules (سجل الموديولات
# وأنواع الأنشطة — sync_registry)، permissions (الصلاحيات المزروعة —
# seed_permissions، وتستدعي sync_registry). لا يستخدم الكود نموذج
# Permission/Group من django.contrib.auth (الأذونات والأدوار مخصصة
# في core)، وصفوف modules/permissions تُعاد بذرها عبر post_migrate
# بعد أي تفريغ غير مثبَّط، فلا أثر وظيفي للاستثناء.
TEST_NON_SERIALIZED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "modules", "permissions"]

# حدّ زمني لكل تست: تست معلّق يفشل باسمه بعد ٥ دقائق بدل أن يستهلك مهلة
# الشارد كلها (٦٠ دقيقة). التفصيل في erp_v3/test_runner.py.
TEST_TIMEOUT_SECONDS = int(os.environ.get("ERP_TEST_TIMEOUT_SECONDS", "300"))
TEST_RUNNER = "erp_v3.test_runner.TimeoutDiscoverRunner"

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
# جذر الملفات الثابتة: الافتراضي داخل الشجرة (collectstatic). حزمة العميل
# المترجمة لا تعرف BASE_DIR وقت التشغيل، فتشغيلها يضبط ERP_STATIC_ROOT على
# مجلد `static` بجوار الملف التنفيذي — انظر tools/owner-toolkit/README-AR.md.
STATIC_ROOT = Path(os.environ.get("ERP_STATIC_ROOT") or (BASE_DIR / "staticfiles"))

# ملفات المرفقات (الحزمة ب): تُرفع عبر API فقط وتُنزَّل بقيد نطاق
# الشركة — لا روابط مباشرة تحت /media/ للوثائق.
MEDIA_URL = "media/"
# المرفقات: نفس منطق STATIC_ROOT — حزمة العميل تضبط ERP_MEDIA_ROOT على مجلد
# دائم بجوار الملف التنفيذي، حتى لا تُفقد المرفقات عند تحديث البرنامج.
MEDIA_ROOT = Path(os.environ.get("ERP_MEDIA_ROOT") or (BASE_DIR / "media"))

# جذر الواجهة المبنية (frontend/dist). مضبوطًا، تخدم الخلفية الواجهة من نفس
# العملية (core/spa.py) — وضع حزمة العميل على 127.0.0.1 بلا Caddy وبلا Node.
# فارغًا (التطوير بـVite، والسحابة خلف Caddy) لا يتغير أي شيء.
FRONTEND_DIST = os.environ.get("FRONTEND_DIST", "").strip()

# مجلد النسخ الاحتياطية التلقائية (قبل التصفير) — يُضبط من BACKUP_DIR،
# والافتراضي backend/backups/. في Docker يُفضَّل ربطه بمجلد دائم
# (انظر docker-compose.yml: مجلد backups).
BACKUP_DIR = os.environ.get("BACKUP_DIR", "") or (BASE_DIR / "backups")

# مجلد المفاتيح (مفتاح تشفير النسخ ومفتاح الحقول): **خارج مجلد البرنامج** —
# يُضبط بـERP_KEYS_DIR، والافتراضي %ProgramData%\Admrail\keys على ويندوز
# و~/.local/share/admrail/keys على لينكس. التثبيتات القديمة تحمله داخل مجلد
# البرنامج (backend/keys) الذي يُستبدل في كل تحديث، فيُنقل تلقائيًا مرة واحدة
# هنا قبل قراءة أي مفتاح، ويُحدَّث مساره في .env.
ERP_KEYS_DIR = os.environ.get("ERP_KEYS_DIR", "")
if not _TESTING:
    from backup.crypto import migrate_install_keys_dir  # noqa: E402

    _keys_migration = migrate_install_keys_dir(base=BASE_DIR, env_path=ENV_FILE)
    for _key_env_name, _key_env_value in (_keys_migration.get("env") or {}).items():
        os.environ[_key_env_name] = _key_env_value

# مفتاح تشفير الحقول: بيئة ← ملف محفوظ مع النسخ ← توليد مرة واحدة.
# في الاختبارات يبقى السلوك القديم (بيئة أو اشتقاق من SECRET_KEY) حتى لا
# تُكتب ملفات مفتاح على القرص أثناء تشغيل المجموعة.
if _TESTING:
    FIELD_ENCRYPTION_KEY = _FIELD_KEY_ENV
    FIELD_ENCRYPTION_KEY_SOURCE = "testing" if _FIELD_KEY_ENV else "derived"
else:
    from core.encryption_key import resolve_field_encryption_key  # noqa: E402

    FIELD_ENCRYPTION_KEY, FIELD_ENCRYPTION_KEY_SOURCE = resolve_field_encryption_key(_FIELD_KEY_ENV)

# مفاتيح سابقة للفك فقط أثناء تدوير المفتاح (بفاصلة بينها). core/fields.py
# كان بيقراها بـgetattr(settings, ...) وsettings ما كانتش تعرّفها أصلًا —
# فضبطها في .env ما كانش بيعمل حاجة، والسطر الجاهز اللي بيطلعه تعارض
# المفتاحين كان بلا فايدة.
FIELD_ENCRYPTION_KEY_PREVIOUS = os.environ.get("FIELD_ENCRYPTION_KEY_PREVIOUS", "")

assert_field_encryption_key(FIELD_ENCRYPTION_KEY, debug=DEBUG, testing=_TESTING)

# تشفير النسخ الاحتياطية (backup/crypto.py): مفتاح مستقل عن مفتاح قاعدة
# البيانات وعن SECRET_KEY. لا بديل مشتق: غيابه يمنع أخذ أي نسخة (لا نسخة
# غير مشفرة تُكتب أبدًا). BACKUP_ENCRYPTION_KEY_FILE بديل للمفتاح كملف
# (Docker secret). *_PREVIOUS: مفاتيح قديمة (فاصلة) للاستعادة فقط.
BACKUP_ENCRYPTION_KEY = os.environ.get("BACKUP_ENCRYPTION_KEY", "")
BACKUP_ENCRYPTION_KEY_FILE = os.environ.get("BACKUP_ENCRYPTION_KEY_FILE", "")
BACKUP_ENCRYPTION_KEY_PREVIOUS = os.environ.get("BACKUP_ENCRYPTION_KEY_PREVIOUS", "")
if _TESTING and not BACKUP_ENCRYPTION_KEY and not BACKUP_ENCRYPTION_KEY_FILE:
    # مفتاح ثابت لتشغيل الاختبارات فقط (manage.py test) — لا يُستخدم خارجها.
    BACKUP_ENCRYPTION_KEY = "ZXJwLXYzLXRlc3Qtb25seS1iYWNrdXAta2V5LTMyYiE="
# مسموح استعادة نسخ قديمة غير مشفرة (.dump قبل التشفير)؟ الافتراضي لا:
# أي ملف بلا تشفير يُرفض، ولا يُفتح الباب إلا بعلم صريح يضبطه مالك السيرفر
# (BACKUP_ALLOW_UNENCRYPTED_RESTORE=true) لاستعادة نسخة قديمة بعينها.
# جذر مجلدات النسخة الثانية المسموح بها: وجهة النسخة الثانية لا تُقبل
# خارج هذا المجلد (Path.resolve().is_relative_to). تركه فارغًا يمنع ضبط
# أي وجهة ثانية — آمن بالتقصير بدل السماح بأي مسار على السيرفر.
BACKUP_SECONDARY_ROOT = os.environ.get("BACKUP_SECONDARY_ROOT", "")

BACKUP_ALLOW_UNENCRYPTED_RESTORE = os.environ.get("BACKUP_ALLOW_UNENCRYPTED_RESTORE", "false").lower() in (
    "1",
    "true",
    "yes",
)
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
        "core.authentication.PasswordChangeAwareTokenAuthentication",
        "core.authentication.PasswordChangeAwareSessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "permissions.permissions.ModulePermission",
    ],
    # أخطاء تحقق Django (full_clean / save) تصل للعميل كـ 400 لا 500.
    "EXCEPTION_HANDLER": "core.exceptions.erp_exception_handler",
    "DEFAULT_PAGINATION_CLASS": "core.pagination.DefaultPagination",
    "PAGE_SIZE": 100,
    # حدود معدل موضعية (تُستخدم في الـviews التي تحدّد throttle_classes):
    # استقبال بصمات الأجهزة وبريد الاختبار كانا مفتوحين بلا أي حد.
    "DEFAULT_THROTTLE_RATES": {
        "device_punch_ingest": os.environ.get("DEVICE_PUNCH_THROTTLE", "240/min"),
        "notification_test_email": os.environ.get("NOTIFICATION_TEST_THROTTLE", "10/hour"),
    },
}

# عمر رمز الدخول (أيام) — يُفرض في core.authentication. 0 تعني بلا انتهاء
# (غير مستحسن، وموثّق في .env.example). الافتراضي 30 يومًا (SEC-05).
AUTH_TOKEN_TTL_DAYS = int(os.environ.get("AUTH_TOKEN_TTL_DAYS", "30"))

# CORS — السماح للكل في DEBUG فقط. في الإنتاج قائمة أصول صريحة
# إلزامية: غيابها أو "*" خطأ تشغيل فوري بدل فتح CORS بصمت.
_cors_origins = [o.strip() for o in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()]
if _cors_origins and _cors_origins != ["*"]:
    CORS_ALLOWED_ORIGINS = _cors_origins
    CORS_ALLOW_ALL_ORIGINS = False
    # ترويسات يرسلها العميل (فرع، إعلان عميل ويب، تأكيد خزينة سالبة/تجاوز
    # موازنة) وترويسات يقرأها من الرد (اسم ملف النسخة) — بلا هذا يفشل أي
    # نشر تكون فيه الواجهة على أصل آخر (VITE_API_URL).
    CORS_ALLOW_HEADERS = (*default_headers, "x-branch", "x-erp-client", "x-confirm-negative-treasury")
    CORS_EXPOSE_HEADERS = ["X-Backup-Filename", "X-Backup-Size", "Content-Disposition"]
elif DEBUG or _TESTING:
    CORS_ALLOW_ALL_ORIGINS = True
else:
    raise ImproperlyConfigured("CORS_ALLOWED_ORIGINS يجب ضبطها بأصول صريحة عند DEBUG=false — السماح للكل للتطوير فقط.")

# --- بوابة الترخيص داخل التطبيق (core/license_gate.py) ---
# الترخيص يُفرض على كل طلب HTTP، لا في ملف التشغيل وحده؛ وأوامر الإدارة
# (migrate، collectstatic، license_check) لا تمر على الطلبات فلا تتأثر.
#   LICENSE_ENFORCEMENT=off  مفتاح إيقاف صريح (تشخيص، أو بيئة بلا ترخيص بعد).
#   ERP_LICENSE_FILE         مسار ملف الترخيص في الحزمة (يضبطه ملف التشغيل).
#   LICENSE_CACHE_SECONDS    عمر كاش نتيجة الفحص: لا قراءة ملف ولا تحقق توقيع
#                            على كل طلب (افتراضي 60 ثانية).
LICENSE_ENFORCEMENT = os.environ.get("LICENSE_ENFORCEMENT", "on").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
LICENSE_FILE = os.environ.get("ERP_LICENSE_FILE", "").strip()
LICENSE_CACHE_SECONDS = int(os.environ.get("LICENSE_CACHE_SECONDS", "60") or 60)

# --- مصادقة الويب: جلسة بكوكي HttpOnly + CSRF بدل رمز في localStorage ---
# الرمز في localStorage يقرأه أي سكربت على الصفحة؛ كوكي الجلسة لا يقرأه
# JavaScript، وCSRF يمنع موقعًا آخر من استخدامه. التفصيل في core/session_auth.py.
#   WEB_SESSION_AUTH=false  مفتاح التراجع: سلوك الرمز القديم حرفيًا بلا أي
#                           تعديل كود (الدخول يرد رمزًا ولا يُنشئ جلسة).
#   SESSION_COOKIE_AGE      افتراضيًا = عمر الرمز نفسه (AUTH_TOKEN_TTL_DAYS)
#                           حتى لا يُقصَّر بقاء المستخدم داخل النظام صامتًا.
#   SESSION_COOKIE_SAMESITE "Lax" افتراضيًا؛ "None" إلزامي حين تكون الواجهة
#                           على أصل آخر (CORS صريح)، وهو يتطلب HTTPS وكوكيز Secure.
WEB_SESSION_AUTH = os.environ.get("WEB_SESSION_AUTH", "true").strip().lower() in ("1", "true", "yes")
if WEB_SESSION_AUTH:
    # AUTH_TOKEN_TTL_DAYS = 0 تعني «بلا انتهاء» في مسار الرمز؛ في الجلسة
    # تُترجم إلى عمر طويل جدًا (10 سنوات) بدل التقصير إلى 14 يومًا الافتراضية.
    _session_ttl_days = AUTH_TOKEN_TTL_DAYS
    _session_default_age = _session_ttl_days * 86400 if _session_ttl_days > 0 else 10 * 365 * 86400
    SESSION_COOKIE_AGE = int(os.environ.get("SESSION_COOKIE_AGE", str(_session_default_age)))
    SESSION_COOKIE_HTTPONLY = True  # المقصد من التغيير: JavaScript لا يقرأ الكوكي
    # SameSite=None يلزم فقط حين تكون الواجهة على أصل آخر بـHTTPS (نشر بـCaddy
    # أو VITE_API_URL على نطاق). أما أصل التطوير المحلي (localhost/127.0.0.1)
    # فالمتصفح يرفض كوكي None بلا Secure، فتضيع جلسة الدخول ويظهر الخطأ
    # «شهادة الحماية (CSRF) مفقودة» — وهو ما كان يحدث لمن ينسخ .env.example
    # كما هو ويشغّل Vite. الاثنان نفس الموقع (Site) باختلاف المنفذ، فيكفيهما Lax.
    _cors_explicit = bool(_cors_origins) and _cors_origins != ["*"]
    _dev_local_origins = DEBUG and all(
        origin.startswith(("http://localhost:", "http://127.0.0.1:")) for origin in _cors_origins
    )
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "").strip() or (
        "None" if _cors_explicit and not _dev_local_origins else "Lax"
    )
    # كوكي CSRF يجب أن يقرأه JavaScript ليرسله في X-CSRFToken (الكوكي نفسه
    # ليس سرًا؛ السر في أن موقعًا آخر لا يستطيع قراءته ولا إرسال الترويسة).
    CSRF_COOKIE_HTTPONLY = False
    CSRF_COOKIE_SAMESITE = SESSION_COOKIE_SAMESITE
    if _cors_origins and _cors_origins != ["*"]:
        # بلا هذا لا يُرسل المتصفح كوكي الجلسة عبر CORS، و"*" غير مسموح مع
        # credentials (وهو مرفوض أصلًا عند DEBUG=false).
        CORS_ALLOW_CREDENTIALS = True

# عملة النظام الافتراضية
DEFAULT_CURRENCY_CODE = os.environ.get("DEFAULT_CURRENCY_CODE", "EGP")

# رفع الملفات — حد 12MB ليتسع لملفات Excel حتى 10MB (الافتراضي 2.5MB).
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024

# البريد الإلكتروني (SMTP) — كل القيم من البيئة؛ في التطوير تُطبع
# الرسائل في وحدة التحكم، وفي الإنتاج تُرسل عبر SMTP.
#   EMAIL_BACKEND=... (افتراضيًا: console في DEBUG، وsmtp في الإنتاج)
#   EMAIL_HOST / EMAIL_PORT / EMAIL_HOST_USER / EMAIL_HOST_PASSWORD
#   EMAIL_USE_TLS (افتراضيًا true) / DEFAULT_FROM_EMAIL
if os.environ.get("EMAIL_BACKEND"):
    EMAIL_BACKEND = os.environ["EMAIL_BACKEND"]
elif DEBUG:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "true").lower() in ("1", "true", "yes")
EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "false").lower() in ("1", "true", "yes")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "ERP-v3 <noreply@localhost>")

# التخزين المؤقت — ذاكرة محلية في التطوير، وRedis في الإنتاج عند
# ضبط REDIS_URL (يتطلب حزمة redis؛ انظر README). لا يُخزَّن أي
# رصيد مرحّل؛ فقط قراءات لوحة المعلومات والتنبيهات بفترات قصيرة.
_REDIS_URL = os.environ.get("REDIS_URL", "").strip()
if _REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": _REDIS_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "erp-v3-cache",
        }
    }

# السجلات: كل سطر يمر على فلتر يحجب قيم الرموز وكلمات المرور قبل كتابته.
# روابط الاستعادة صارت تحمل الرمز في fragment (لا يصل للسيرفر)، لكن رابطًا
# قديمًا أو عنوانًا ملصوقًا في شريط المتصفح قد يحمل ?token= في مسار الطلب،
# فلا يُكتب في السجل. لا يُغيّر هذا الإعداد بقية اللوجرات (propagate كما هو).
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "redact_secrets": {"()": "core.log_redaction.RedactSecretsFilter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["redact_secrets"],
        },
    },
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}


# CSP Report-Only — لا يحجب، ويُطفأ بـCSP_REPORT_ONLY=false بعد التفعيل الكامل.
CSP_REPORT_ONLY_ENABLED = os.environ.get("CSP_REPORT_ONLY", "true").strip().lower() in ("1", "true", "yes")
