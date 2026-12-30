"""تشفير النسخ الاحتياطية وفك تشفيرها (AES-256-GCM بالتدفق).

الهدف: ملف النسخة لا يُقرأ ولا يُستعاد لمن يأخذه بلا مفتاح النسخ.
صيغة pg_dump -Fc ضغط وتنسيق فقط، وليست تشفيرًا؛ لذلك يُشفَّر الملف
كله قبل أن يُكتب على أي وجهة (الأساسية أو الثانية أو التنزيل).

المفتاح مستقل عن مفتاح قاعدة البيانات وعن SECRET_KEY وعن
FIELD_ENCRYPTION_KEY: يأتي من BACKUP_ENCRYPTION_KEY (أو الملف
BACKUP_ENCRYPTION_KEY_FILE) — 32 بايت بصيغة base64 (نفس شكل
Fernet.generate_key()). للتدوير: المفتاح القديم يُوضع في
BACKUP_ENCRYPTION_KEY_PREVIOUS (يفصل بينها فاصلة) فتبقى النسخ القديمة
قابلة للاستعادة، والنسخ الجديدة تُشفَّر بالحالي فقط.

تنسيق الملف (الإصدار 1):
  رأس (37 بايت): "ERPBKENC" | إصدار(1) | معرّف المفتاح(8) | ملح(16) | حجم القطعة(4)
  بصمة المفتاح (32 بايت): HMAC-SHA256 على الرأس بمفتاح الملف
  ثم قطع: كل قطعة AES-GCM بمفتاح ملف مشتق (HKDF-SHA256 من المفتاح + الملح)،
  nonce = رقم القطعة(8) + علامة "آخر قطعة"(1) + 3 أصفار، والرأس كله AAD.

الضمانات: أي تعديل في أي بايت (الرأس أو أي قطعة) يُرفض، والقطع أو
الإضافة أو إعادة ترتيب القطع تُرفض (رقم القطعة وعلامة النهاية داخل
التوثيق)، والمفتاح الخطأ يُميَّز برسالة مستقلة عن الملف التالف.
"""

import base64
import binascii
import logging
import hashlib
import hmac
import os
import struct
import sys
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

logger = logging.getLogger(__name__)

MAGIC = b"ERPBKENC"
VERSION = 1
CHUNK_SIZE = 1024 * 1024  # 1 ميغابايت لكل قطعة
TAG_SIZE = 16
_HEADER_LEN = len(MAGIC) + 1 + 8 + 16 + 4
_KEYCHECK_LEN = 32
_PREAMBLE_LEN = _HEADER_LEN + _KEYCHECK_LEN
_MAX_CHUNK = 64 * 1024 * 1024  # سقف معقول لحجم القطعة المعلن في الرأس


class BackupCryptoError(ValueError):
    """خطأ تشفير: الرسالة بالعربية وتُعرض للمستخدم كما هي."""


class WrongKeyError(BackupCryptoError):
    """الملف مشفر لكن لا يوجد عندنا مفتاح يطابقه."""


class TamperedFileError(BackupCryptoError):
    """الملف مشفر بمفتاح صحيح لكن محتواه معدَّل أو مقطوع أو تالف."""


# ---------------------------------------------------------------------------
# المفاتيح
# ---------------------------------------------------------------------------


GENERATE_KEY_COMMAND = 'python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())"'
GENERATE_KEY_HELP = (
    "ولّد مفتاحًا صحيحًا بهذا الأمر ثم ضعه في .env (وعلى ويندوز PowerShell: "
    '$env:BACKUP_ENCRYPTION_KEY = "<المفتاح>"): '
    + GENERATE_KEY_COMMAND
    + " — التفاصيل في README، قسم BACKUP_ENCRYPTION_KEY."
)


def _decode_key(text, label):
    try:
        raw = base64.urlsafe_b64decode(text.strip().encode())
    except (binascii.Error, ValueError):
        raise BackupCryptoError(f"{label} ليس base64 صالحًا. {GENERATE_KEY_HELP}") from None
    if len(raw) != 32:
        raise BackupCryptoError(
            f"{label} يجب أن يكون 32 بايت بعد فك base64 (الطويل الحالي {len(raw)} بايت). {GENERATE_KEY_HELP}"
        )
    return raw


def _autogenerate_dev_key():
    """مفتاح تطوير تلقائي في أول تشغيل (DEBUG فقط) يُكتب في .env.

    الإنتاج لا يولّد مفتاحًا صامتًا: المفتاح الضائع يعني نسخًا قديمة لا
    تُستعاد، فالقرار قرار صاحبه. في التطوير الأولوية أن يفتح البرنامج
    بلا توقف، فيُولَّد المفتاح ويُحفظ في .env مع تحذير صريح.
    """
    if not getattr(settings, "DEBUG", False):
        return ""
    # لا توليد داخل الاختبارات: اختبارات النسخ تفحص غياب المفتاح صراحةً.
    if getattr(settings, "TESTING", False):
        return ""
    from pathlib import Path

    env_path = Path(getattr(settings, "BASE_DIR", ".")) / ".env"
    existing = ""
    try:
        existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    except OSError:
        existing = ""
    # مفتاح مكتوب في .env من تشغيل سابق يُعاد استخدامه — لا مفتاح جديد كل
    # استدعاء (المفتاح الجديد يجعل نسخ نفس العملية غير قابلة للفك معًا).
    for line in existing.splitlines():
        if line.strip().startswith("BACKUP_ENCRYPTION_KEY="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raw = base64.b64encode(os.urandom(32)).decode()
    try:
        if "BACKUP_ENCRYPTION_KEY" not in existing:
            prefix = "" if existing.endswith("\n") or not existing else "\n"
            env_path.write_text(
                existing
                + prefix
                + "# مفتاح تشفير النسخ الاحتياطية — وُلّد تلقائيًا في أول تشغيل (تطوير).\n"
                + "# احتفظ بنسخة منه خارج السيرفر: بدونه لا تُستعاد النسخ القديمة.\n"
                + f"BACKUP_ENCRYPTION_KEY={raw}\n",
                encoding="utf-8",
            )
    except OSError:
        # تعذّر الكتابة (قرص للقراءة فقط مثلًا): المفتاح يعمل لهذه الجلسة فقط.
        print(
            "تحذير: وُلّد مفتاح نسخ احتياطي مؤقت لهذه الجلسة وتعذّرت كتابته في .env — "
            "النسخ المأخوذة الآن لن تُستعاد بعد إعادة التشغيل. " + GENERATE_KEY_HELP,
            file=sys.stderr,
        )
    print(
        "ملاحظة: وُلّد مفتاح تشفير نسخ احتياطي تلقائيًا في أول تشغيل (تطوير) وحُفظ في .env. احتفظ بنسخة منه خارج السيرفر.",
        file=sys.stderr,
    )
    return raw


def _forbidden_values():
    """قيم لا يجوز أن يساويها مفتاح النسخ (استقلال المفتاح)."""
    out = set()
    for name in ("FIELD_ENCRYPTION_KEY", "SECRET_KEY"):
        value = (getattr(settings, name, "") or "").strip()
        if value:
            out.add(value)
    return out


def load_keys():
    """يعيد (المفتاح الحالي, [كل المفاتيح المقبولة للفك]) كبايتات خام.

    يرفع BackupCryptoError إن لم يُضبط مفتاح أو كان غير صالح أو يساوي
    مفتاح قاعدة البيانات/التطبيق. لا بديل صامت ولا مفتاح مشتق.
    """
    text = (getattr(settings, "BACKUP_ENCRYPTION_KEY", "") or "").strip()
    key_file = (getattr(settings, "BACKUP_ENCRYPTION_KEY_FILE", "") or "").strip()
    if not text and key_file:
        # المفتاح القديم داخل مجلد النسخ: يُنقل مرة واحدة إلى مكانه الجديد،
        # وأي مسار مخصص جوّه مجلد النسخ يُرفض بصراحة (بند ١٢٩).
        key_path = _relocate_legacy_configured_key(Path(key_file))
        assert_key_outside_backups(key_path)
        try:
            text = key_path.read_text(encoding="utf-8").strip()
        except OSError:
            raise BackupCryptoError("تعذّرت قراءة ملف مفتاح النسخ الاحتياطي (BACKUP_ENCRYPTION_KEY_FILE).")
    if not text:
        text = _autogenerate_dev_key()
    if not text:
        raise BackupCryptoError(
            "مفتاح تشفير النسخ الاحتياطي غير مضبوط — اضبط BACKUP_ENCRYPTION_KEY "
            "(أو BACKUP_ENCRYPTION_KEY_FILE) قبل أخذ أي نسخة. لا تُكتب نسخة غير مشفرة. " + GENERATE_KEY_HELP
        )
    if text in _forbidden_values():
        raise BackupCryptoError("مفتاح النسخ الاحتياطي يجب أن يكون مستقلًا عن SECRET_KEY و FIELD_ENCRYPTION_KEY.")
    current = _decode_key(text, "BACKUP_ENCRYPTION_KEY")
    keys = [current]
    previous = (getattr(settings, "BACKUP_ENCRYPTION_KEY_PREVIOUS", "") or "").strip()
    for part in [p for p in previous.split(",") if p.strip()]:
        key = _decode_key(part, "BACKUP_ENCRYPTION_KEY_PREVIOUS")
        if key not in keys:
            keys.append(key)
    for key in _previous_keys_from_file():
        if key not in keys:
            keys.append(key)
    # تدوير جارٍ: المفتاح الجديد هو الحالي، والقديم يبقى مقبولًا للفك حتى
    # تنتهي إعادة تشفير كل النسخ. هذا ما يجعل الاستعادة تعمل في منتصف
    # التدوير وبعد انقطاعه (الملفات المرمزة بالقديم والجديد معًا).
    try:
        from . import rotation

        pair = rotation.rotation_key_pair()
    except Exception:  # noqa: BLE001 — حالة تالفة لا تمنع الفك بالمفاتيح المضبوطة
        pair = None
    if pair is not None:
        new_key, old_keys = pair
        current = new_key
        if new_key not in keys:
            keys.insert(0, new_key)
        for key in old_keys:
            if key not in keys:
                keys.append(key)
    return current, keys


# مجلد مفاتيح مستقل عن مجلد النسخ (بند ١٢٩): المفتاح جوّه مجلد النسخ يعني
# أن أي نسخة من المجلد — أو أي مشترك على الشبكة — تاخد النسخ المشفّرة
# ومفتاحها مع بعض، فيسقط التشفير كله بلا أي خطأ ظاهر.
KEY_DIR_NAME = "keys"
KEY_FILE_NAME = "backup_encryption.key"
# متغير البيئة الذي ينقل مجلد المفاتيح كله (Docker/سيرفر بمجلد بيانات خاص).
KEYS_DIR_ENV = "ERP_KEYS_DIR"
# المسار القديم (داخل مجلد النسخ) — يُنقل تلقائيًا مرة واحدة عند أول استخدام.
LEGACY_KEY_RELATIVE = ("backups", "backup_encryption.key")


def backup_dirs():
    """مجلدات النسخ الفعلية: الافتراضي وBACKUP_DIR وجذر الوجهة الثانية.

    الوجهة الثانية تحمل نسخًا مشفّرة أيضًا (بند ٤١): مفتاح داخل جذرها
    يسافر مع أي نسخ للمجلد كما يسافر من مجلد النسخ الأساسي تمامًا.
    """
    base = Path(getattr(settings, "BASE_DIR", ".") or ".")
    dirs = {(base / "backups")}
    for setting in ("BACKUP_DIR", "BACKUP_SECONDARY_ROOT"):
        configured = str(getattr(settings, setting, "") or "").strip()
        if configured:
            dirs.add(Path(configured))
    # المجلد اللي النسخ بتتكتب فيه فعلًا: في حزمة عميل قد يختلف عن
    # BACKUP_DIR (قيمة داخل مجلد البرنامج بتستبدل بافتراضي آمن)، والمفتاح
    # لازم يبقى بره المكان اللي النسخ فيه — لا بره قيمة ما بتُستخدمش.
    # `backup_dir_target` مش `backup_dir`: دي دالة فحص، ومش مطلوب منها
    # تعمل مجلد على القرص (كانت بتنشئه بمجرد فحص مكان المفتاح).
    try:
        from . import services

        dirs.add(services.backup_dir_target()[0])
    except Exception:  # noqa: BLE001 — فحص المفتاح لا يسقط بسبب مكان النسخ
        pass
    resolved = set()
    for directory in dirs:
        try:
            resolved.add(directory.resolve())
        except OSError:
            continue
    return resolved


def assert_key_outside_backups(path):
    """يرفض مفتاحًا داخل مجلد النسخ — التشفير مع مفتاحه في مكان واحد لا يشفّر."""
    target = Path(path)
    try:
        resolved = target.resolve()
    except OSError:
        return target
    for directory in backup_dirs():
        if resolved == directory or directory in resolved.parents:
            raise BackupCryptoError(
                f"ملف مفتاح النسخ داخل مجلد النسخ نفسه ({target}) — أي نسخة من المجلد تحمل المفتاح "
                "مع النسخ المشفّرة، والتشفير بلا معنى. انقل المفتاح خارج مجلد النسخ وحدّث "
                "BACKUP_ENCRYPTION_KEY_FILE."
            )
    return target


def _setting(name, default=""):
    """قيمة إعداد بأمان حتى لو نُودِيت أثناء تحميل settings نفسها.

    نقل مجلد المفاتيح يحدث في أول تحميل للإعدادات (قبل أن تصير settings
    مهيأة)، وgetattr على LazySettings وقتها يرفع ImproperlyConfigured لا
    AttributeError — فالقراءة هنا محمية صراحةً.
    """
    try:
        if not settings.configured:
            return default
        return getattr(settings, name, default)
    except Exception:  # noqa: BLE001 — إعدادات لم تكتمل بعد
        return default


def keys_dir():
    """مجلد المفاتيح — **خارج مجلد البرنامج**، مرة واحدة لكل تنصيب.

    المفاتيح كانت في BASE_DIR/keys (داخل مجلد البرنامج)، ومجلد البرنامج
    يُستبدل في كل تحديث/إعادة تثبيت. حذفه يعني مفتاح نسخ ضائع (كل النسخ
    القديمة لا تُستعاد) ومفتاح حقول يُولَّد جديدًا صامتًا (أرقام الموظفين
    القومية لا تُفك). هنا يُحفظ في مجلد بيانات ثابت، بنفس منطق BACKUP_DIR
    وMEDIA_ROOT:

      * ERP_KEYS_DIR إن كان مضبوطًا (Docker، أو مجلد على قرص آخر).
      * ويندوز: %ProgramData%\Admrail\keys (ACL النظام، لا يُمسّ بالتحديث).
      * لينكس: $XDG_DATA_HOME/admrail/keys أو ~/.local/share/admrail/keys.

    المجلد يُنشأ بصلاحية 0700 عند أول استخدام (write_key_file/ensure_backup_key).
    """
    configured = (os.environ.get(KEYS_DIR_ENV) or _setting("ERP_KEYS_DIR") or "").strip()
    if configured:
        return Path(configured)
    if _setting("TESTING", False):
        # الاختبارات: مجلد مفاتيح داخل BASE_DIR المؤقت — وإلا كتبت كل مجموعة
        # الاختبارات مفاتيح في مجلد المستخدم الحقيقي (~/.local/share)، وهو
        # تلويث لجهاز المطوّر وتشابك بين تشغيلات متوازية.
        return Path(_setting("BASE_DIR", ".") or ".") / KEY_DIR_NAME
    return Path(default_keys_dir_text())


def default_keys_dir_text() -> str:
    """نص المسار الافتراضي — منفصل عن Path حتى يُختبر على أي منصة.

    Path على لينكس يرفض بناء مسار ويندوز (WindowsPath غير مدعوم هناك)،
    فالاختبار يفحص النص بينما البناء الفعلي يحدث على المنصة الحقيقية.
    """
    if os.name == "nt":
        program_data = (os.environ.get("PROGRAMDATA") or "").strip() or r"C:\ProgramData"
        return program_data.rstrip("\\/") + "\\Admrail\\keys"
    xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return str(base / "admrail" / "keys")


def key_file_path():
    """مسار ملف المفتاح: BACKUP_ENCRYPTION_KEY_FILE أو <مجلد المفاتيح>/backup_encryption.key."""
    configured = (getattr(settings, "BACKUP_ENCRYPTION_KEY_FILE", "") or "").strip()
    if configured:
        return Path(configured)
    return keys_dir() / KEY_FILE_NAME


def _relocate_legacy_configured_key(configured_path):
    """مسار مفتاح مضبوط في .env يشير للمكان القديم داخل مجلد النسخ → يُنقل.

    `record_key_file_in_env` كان يكتب المسار القديم في .env، فكل تثبيت قائم
    يحمله صريحًا. النقل مرة واحدة يحفظ قابلية فك النسخ القديمة (نفس المفتاح)
    ويخرج به من مجلد النسخ.
    """
    base = Path(getattr(settings, "BASE_DIR", ".") or ".")
    legacy = base.joinpath(*LEGACY_KEY_RELATIVE)
    try:
        if Path(configured_path).resolve() != legacy.resolve():
            return Path(configured_path)
    except OSError:
        return Path(configured_path)
    moved = migrate_legacy_key_file(force=True)
    return moved or key_file_path()


def migrate_legacy_key_file(*, force=False):
    """ينقل المفتاح القديم من مجلد النسخ إلى مكانه الجديد (مرة واحدة).

    الترقية لا تكسر التثبيتات القائمة: المفتاح نفسه ينتقل كما هو (فيبقى
    فك النسخ القديمة ممكنًا)، ويُسجَّل مساره الجديد في .env.
    """
    if not force and (getattr(settings, "BACKUP_ENCRYPTION_KEY_FILE", "") or "").strip():
        return None
    base = Path(getattr(settings, "BASE_DIR", ".") or ".")
    legacy = base.joinpath(*LEGACY_KEY_RELATIVE)
    # المكان الجديد الافتراضي بغض النظر عن المسار المضبوط (هو نفسه القديم هنا).
    target = keys_dir() / KEY_FILE_NAME
    if not legacy.is_file():
        return None
    if target.exists():
        try:
            legacy_text = legacy.read_text(encoding="utf-8").strip()
            same = target.read_text(encoding="utf-8").strip() == legacy_text
        except OSError:
            # تعذّرت القراءة: لا حذف ولا نقل على عمى — يبقى ويُحذَّر.
            logger.warning("تعذّرت قراءة مفتاح النسخ القديم داخل مجلد النسخ: %s", legacy)
            return None
        if same:
            # نسخة مكررة من المفتاح نفسه داخل مجلد النسخ: حذفها لا يفقد
            # شيئًا، وبقاؤها يعني أن نسخ المجلد يحمل المفتاح مع النسخ.
            try:
                legacy.unlink()
            except OSError:
                logger.warning("تعذّر حذف نسخة المفتاح المكررة داخل مجلد النسخ: %s", legacy)
            return None
        # مفتاحان مختلفان (بند ٤١): القديم لا يبقى داخل مجلد النسخ
        # بتحذير سجل فقط — يُنقل لمجلد المفاتيح باسم مميّز ببصمته،
        # فيبقى متاحًا لضبط BACKUP_ENCRYPTION_KEY_PREVIOUS بلا أن
        # يسافر مع أي نسخ لمجلد النسخ.
        import hashlib

        digest = hashlib.sha256(legacy_text.encode("utf-8")).hexdigest()[:8]
        preserved = target.parent / f"backup_encryption.legacy-{digest}.key"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            suffix = 0
            while preserved.exists() and preserved.read_text(encoding="utf-8").strip() != legacy_text:
                # اسم محجوز بمفتاح مختلف آخر: لا كتابة فوقه أبدًا.
                suffix += 1
                preserved = target.parent / f"backup_encryption.legacy-{digest}-{os.getpid()}-{suffix}.key"
            os.replace(legacy, preserved)
            try:
                os.chmod(preserved, 0o600)
            except OSError:
                pass
        except OSError:
            logger.warning(
                "مفتاحا نسخ مختلفان وتعذّر نقل القديم من مجلد النسخ: %s. انقله يدويًا خارج مجلد النسخ فورًا.",
                legacy,
            )
            return None
        logger.warning(
            "مفتاحا نسخ مختلفان: %s (الجديد) والقديم نُقل إلى %s خارج مجلد النسخ. "
            "الترقية تستخدم الجديد، والنسخ المشفّرة بالقديم لن تُفك إلا بضبط "
            "BACKUP_ENCRYPTION_KEY_PREVIOUS بمحتوى الملف المنقول.",
            target,
            preserved,
        )
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    os.replace(legacy, target)
    try:
        record_key_file_in_env(target)
    except OSError:
        pass
    return target


def generate_key_text():
    """مفتاح 32 بايت بصيغة base64 (نفس شكل المفتاح المقبول)."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


def ensure_backup_key(*, path=None, env_path=None, force_new=False):
    """يضمن وجود مفتاح نسخ صالح على القرص — ويعيد (النص، هل أُنشئ الآن).

    التثبيت النظيف كان بلا مسار يجهّز المفتاح: غيابه يوقف أول نسخة
    (وسياسة البرنامج ترفض أي نسخة غير مشفرة)، فلا بد من نقطة تجهيز
    صريحة يناديها معالج الإعداد الأول أو أداة المالك. المفتاح الموجود
    لا يُستبدل أبدًا (استبداله يمحو قابلية استعادة كل نسخة قديمة)؛
    force=True للتدوير اليدوي فقط وبعد نقل القديم إلى
    BACKUP_ENCRYPTION_KEY_PREVIOUS.

    مسار مضبوط صراحةً في BACKUP_ENCRYPTION_KEY_FILE وملفه غائب = مفتاح
    ضاع (تحديث حذف مجلد المفاتيح مثلًا)، لا تثبيت جديد: توليد مفتاح
    مكانه صامتًا يجعل كل النسخ القديمة غير قابلة للاستعادة برسالة
    «مفتاح غير مطابق» بلا أن يعرف أحد السبب. هنا يُرفض بخطأ صريح،
    والتوليد يحتاج force_new=True من صاحبه وهو يعلم أنه يبدأ مفاتيح جديدة.
    """
    from_env = (getattr(settings, "BACKUP_ENCRYPTION_KEY", "") or "").strip()
    if from_env:
        # مفتاح البيئة هو الذي يقرأه البرنامج فعلًا، فوجود ملف آخر لا يعني مفتاحًا آخر.
        _decode_key(from_env, "BACKUP_ENCRYPTION_KEY")
        return from_env, False
    configured = str(getattr(settings, "BACKUP_ENCRYPTION_KEY_FILE", "") or "").strip()
    if path is not None:
        target = Path(path)
    else:
        # نفس مسار load_keys: التثبيت القائم يحمل المسار القديم صريحًا في .env،
        # فلازم يُنقل هنا كمان — وإلا أول لمسة من هنا تفشل بخطأ بينما الترقية
        # من load_keys تنجح (الترقية كانت تقف حسب مين لمس المفتاح الأول).
        if configured:
            target = _relocate_legacy_configured_key(Path(configured))
        else:
            target = migrate_legacy_key_file() or key_file_path()
    assert_key_outside_backups(target)
    if target.exists():
        existing = target.read_text(encoding="utf-8").strip()
        if existing:
            _decode_key(existing, "BACKUP_ENCRYPTION_KEY_FILE")
            return existing, False
    if configured and not force_new and Path(configured).resolve() == target.resolve():
        raise BackupCryptoError(
            f"ملف مفتاح النسخ المضبوط في BACKUP_ENCRYPTION_KEY_FILE غير موجود ({target}). "
            "هذا يعني أن المفتاح ضاع — وكل نسخة مشفّرة به لن تُستعاد بمفتاح آخر. "
            "أعد ملف المفتاح من نسختك المحفوظة خارج السيرفر (أو من مجلد keys في نسخة احتياطية للبرنامج). "
            "لو قررت البدء بمفتاح جديد وترك النسخ القديمة، شغّل init_backup_key --force-new "
            "(أو ensure_backup_key(force_new=True)) بعد أن تحفظ الملف المفقود."
        )
    text = generate_key_text()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    descriptor = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text + "\n")
    os.replace(temp, target)
    record_key_file_in_env(target, env_path=env_path)
    return text, True


def record_key_file_in_env(key_path, *, env_path=None):
    """يسجّل BACKUP_ENCRYPTION_KEY_FILE في .env حتى يقرأه البرنامج بعد إعادة التشغيل.

    لا يُكتب المفتاح نفسه في .env — المسار فقط، والملف نفسه بصلاحية 0600.
    """
    target = Path(env_path) if env_path else Path(getattr(settings, "BASE_DIR", ".") or ".") / ".env"
    try:
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
    except OSError:
        return False
    if "BACKUP_ENCRYPTION_KEY" in existing:
        return False
    line = f"BACKUP_ENCRYPTION_KEY_FILE={key_path}\n"
    try:
        with open(target, "a", encoding="utf-8") as handle:
            if existing and not existing.endswith("\n"):
                handle.write("\n")
            handle.write("# مفتاح تشفير النسخ الاحتياطية — لا تفقده: بدونه لا تُستعاد النسخ\n")
            handle.write(line)
    except OSError:
        return False
    return True


def key_id(key):
    return hashlib.sha256(b"erp-v3-backup-key-id" + key).digest()[:8]


def key_text(key: bytes) -> str:
    """نص المفتاح (base64 urlsafe) — الشكل الذي يُقبل في الإعدادات."""
    return base64.urlsafe_b64encode(key).decode("ascii")


def file_key_id(path) -> bytes:
    """معرّف المفتاح المسجل في رأس الملف المشفر (8 بايت).

    يُستخدم في التدوير لمعرفة أي نسخة تحتاج إعادة تشفير وأيها تم فعلًا.
    """
    with open(path, "rb") as handle:
        head = handle.read(len(MAGIC) + 1 + 8)
    if len(head) < len(MAGIC) + 9 or head[: len(MAGIC)] != MAGIC:
        raise BackupCryptoError("الملف ليس نسخة مشفرة من هذا البرنامج.")
    return head[len(MAGIC) + 1 : len(MAGIC) + 9]


def previous_key_file():
    """ملف المفاتيح السابقة (للقراءة فقط) — بديل ملفي عن متغير البيئة.

    بعد تدوير ناجح يُسجَّل القديم هنا، فيظل الفك ممكنًا على أي تثبيت
    بلا خطوة يدوية في .env.
    """
    return key_file_path().parent / "backup_encryption.previous"


def _previous_keys_from_file():
    path = previous_key_file()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    keys = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            keys.append(_decode_key(line, "مفتاح سابق"))
        except BackupCryptoError:
            logger.warning("مفتاح سابق غير صالح في %s — تم تجاهله", path)
    return keys


def write_key_file(text: str, *, path=None) -> Path:
    """يكتب نص المفتاح في ملف المفاتيح بصلاحية 0600 (استبدال ذري)."""
    target = Path(path) if path else key_file_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target.parent, 0o700)
    except OSError:
        pass
    temp = target.with_name(f".{target.name}.{os.urandom(4).hex()}")
    descriptor = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text.strip() + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, target)
    return target


def append_previous_key_texts(texts) -> Path:
    """يضيف مفاتيح قديمة إلى ملف المفاتيح السابقة بلا تكرار."""
    path = previous_key_file()
    existing = []
    try:
        existing = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        existing = []
    merged = list(existing)
    for text in texts:
        text = (text or "").strip()
        if text and text not in merged:
            merged.append(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write("# مفاتيح نسخ سابقة — للقراءة فقط. لا تُحذف قبل التأكد أن كل نسخة مشفرة بالمفتاح الحالي.\n")
        for line in merged:
            handle.write(line + "\n")
    return path


def _file_key(master, salt):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"erp-v3-backup-file-key").derive(master)


def _keycheck(file_key, header):
    return hmac.new(file_key, b"erp-v3-backup-keycheck" + header, hashlib.sha256).digest()


def _nonce(index, final):
    return struct.pack(">QB", index, 1 if final else 0) + b"\x00\x00\x00"


# ---------------------------------------------------------------------------
# التشفير
# ---------------------------------------------------------------------------


def is_encrypted_file(path):
    try:
        with open(path, "rb") as f:
            return f.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def encrypt_file(src, dst, key=None):
    """يشفّر src إلى dst (كتابة في ملف مؤقت ثم استبدال ذري).

    لا يظهر dst أبدًا إلا كاملًا ومشفرًا. عند أي فشل لا يبقى ملف.
    """
    if key is None:
        key = load_keys()[0]
    dst = Path(dst)
    salt = os.urandom(16)
    header = MAGIC + bytes([VERSION]) + key_id(key) + salt + struct.pack(">I", CHUNK_SIZE)
    fkey = _file_key(key, salt)
    aead = AESGCM(fkey)
    tmp = dst.with_name(f".{dst.name}.{os.urandom(4).hex()}.part")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            out.write(header)
            out.write(_keycheck(fkey, header))
            index = 0
            current = inp.read(CHUNK_SIZE)
            while True:
                nxt = inp.read(CHUNK_SIZE) if len(current) == CHUNK_SIZE else b""
                final = not nxt
                out.write(aead.encrypt(_nonce(index, final), current, header))
                if final:
                    break
                current = nxt
                index += 1
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, dst)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return dst


# ---------------------------------------------------------------------------
# الفك والتحقق
# ---------------------------------------------------------------------------


def _read_preamble(f):
    raw = f.read(_PREAMBLE_LEN)
    if len(raw) < _PREAMBLE_LEN or raw[: len(MAGIC)] != MAGIC:
        raise TamperedFileError("رأس الملف المشفر تالف أو مقطوع — لن يُستعاد.")
    header, check = raw[:_HEADER_LEN], raw[_HEADER_LEN:]
    if header[len(MAGIC)] != VERSION:
        raise BackupCryptoError("إصدار تنسيق النسخة المشفرة غير مدعوم في هذا البرنامج.")
    kid = header[len(MAGIC) + 1 : len(MAGIC) + 9]
    salt = header[len(MAGIC) + 9 : len(MAGIC) + 25]
    (chunk,) = struct.unpack(">I", header[-4:])
    if chunk < 1 or chunk > _MAX_CHUNK:
        raise TamperedFileError("رأس الملف المشفر تالف — لن يُستعاد.")
    return header, kid, salt, check, chunk


def _stream(src, keys):
    """مولّد يعيد قطع النص الصريح بعد التحقق من كل قطعة. يرفع عند أي خلل."""
    with open(src, "rb") as f:
        header, kid, salt, check, chunk = _read_preamble(f)
        candidates = [k for k in keys if key_id(k) == kid] or []
        master = None
        fkey = None
        for k in candidates:
            fk = _file_key(k, salt)
            if hmac.compare_digest(_keycheck(fk, header), check):
                master, fkey = k, fk
                break
        if master is None:
            if candidates:
                # معرّف المفتاح يطابق لكن البصمة لا تطابق: الرأس نفسه معدَّل.
                raise TamperedFileError("رأس الملف المشفر معدَّل أو تالف — لن يُستعاد.")
            raise WrongKeyError(
                "مفتاح النسخ الاحتياطي الحالي لا يطابق مفتاح هذا الملف — "
                "استخدم المفتاح الذي شُفّرت به النسخة (BACKUP_ENCRYPTION_KEY_PREVIOUS للمفاتيح القديمة)."
            )
        aead = AESGCM(fkey)
        frame = chunk + TAG_SIZE
        index = 0
        current = f.read(frame)
        if len(current) < TAG_SIZE:
            raise TamperedFileError("الملف المشفر مقطوع — لن يُستعاد.")
        while True:
            nxt = f.read(frame) if len(current) == frame else b""
            final = not nxt
            try:
                yield aead.decrypt(_nonce(index, final), current, header)
            except InvalidTag:
                raise TamperedFileError("الملف المشفر معدَّل أو مقطوع أو تالف (فشل التحقق من السلامة) — لن يُستعاد.")
            if final:
                return
            current = nxt
            index += 1


def verify_encrypted_file(src, keys=None):
    """يتحقق من سلامة الملف كله ومطابقته للمفتاح دون كتابة أي نص صريح."""
    if keys is None:
        keys = load_keys()[1]
    for _ in _stream(src, keys):
        pass


def decrypt_file(src, dst, keys=None):
    """يفك src إلى dst بعد التحقق من كل قطعة؛ عند الفشل يُحذف dst."""
    if keys is None:
        keys = load_keys()[1]
    dst = Path(dst)
    try:
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out:
            for block in _stream(src, keys):
                out.write(block)
    except BaseException:
        try:
            dst.unlink()
        except OSError:
            pass
        raise
    return dst


# ---------------------------------------------------------------------------
# نقل مجلد المفاتيح من مجلد البرنامج إلى مجلد البيانات (مرة واحدة)
# ---------------------------------------------------------------------------

INSTALL_KEYS_DIRNAME = "keys"
# ملفات المفاتيح وحالتها التي تنتقل معها: المفتاح الحالي، المفاتيح السابقة،
# مفتاح الحقول، وملف حالة التدوير الجاري (لو بقي في القديم لبدأ التدوير من
# الصفر بعد النقل). تقارير التدوير مجلد كامل ينتقل كذلك.
MIGRATED_KEY_NAMES = (
    KEY_FILE_NAME,
    "backup_encryption.previous",
    "field_encryption.key",
    "backup_key_rotation.json",
)
MIGRATED_KEY_DIRS = ("rotation-reports",)
ENV_KEY_PATH_VARS = ("BACKUP_ENCRYPTION_KEY_FILE", "FIELD_ENCRYPTION_KEY_FILE")


def _move_key_file(src: Path, dest: Path) -> None:
    """نقل ملف مفتاح بين قرصين مختلفين أيضًا (EXDEV)، بصلاحية 0600."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, dest)
    except OSError:
        data = src.read_bytes()
        descriptor = os.open(dest, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if dest.read_bytes() != data:
            raise OSError("نسخة المفتاح المنقولة لا تطابق الأصل")
        src.unlink()
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass


def _rewrite_env_key_paths(env_file, old_dir: Path, new_dir: Path) -> dict:
    """يحدّث مسارات المفاتيح في .env التي تشير لمجلد البرنامج القديم.

    بلا هذا يبقى .env يقول `BACKUP_ENCRYPTION_KEY_FILE=backend/keys/...`
    بعد نقل الملف، فيفشل كل نسخ برسالة «تعذّرت قراءة ملف المفتاح» وهو في
    مكانه الجديد. القيم التي تشير لمكان مخصص آخر لا تُمسّ.
    """
    updated = {}
    path = Path(env_file)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return updated
    lines = text.splitlines()
    changed = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if key not in ENV_KEY_PATH_VARS:
            continue
        raw = value.strip().strip('"').strip("'")
        if not raw:
            continue
        try:
            resolved = Path(raw).resolve()
            inside = resolved == old_dir or old_dir in resolved.parents
        except OSError:
            inside = raw.startswith(str(old_dir))
        if not inside:
            continue
        new_value = new_dir / Path(raw).name
        lines[index] = f"{key}={new_value}"
        updated[key] = str(new_value)
        changed = True
    if changed:
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            logger.warning("تعذّر تحديث مسارات المفاتيح في %s بعد نقلها.", path)
            return {}
    return updated


def migrate_install_keys_dir(*, base=None, target=None, env_path=None) -> dict:
    """ينقل مجلد `keys` من مجلد البرنامج إلى مجلد البيانات — مرة واحدة.

    التحديث أو إعادة فتح ZIP فوق التثبيت يستبدل مجلد البرنامج، وكان مجلد
    المفاتيح داخله: فيضيع مفتاح النسخ (النسخ القديمة لا تُستعاد) ويُولَّد
    مفتاح حقول جديد صامت (الأرقام القومية لا تُفك). النقل هنا تلقائي وعند
    أول تشغيل بعد التحديث:

      * لا يستبدل مفتاحًا موجودًا في الوجهة أبدًا: ملف مطابق يُحذف من
        القديم، وملف مختلف يبقى في مكانه ويُسجَّل «تعارض» صريح للمراجعة.
      * المفاتيح السابقة وملف حالة التدوير وتقاريره تنتقل معه.
      * .env يُحدَّث للمسار الجديد، ويُعاد في التقرير ليضبطه المستدعي في
        العملية الحالية بلا إعادة تشغيل.
      * قابل للتكرار: تشغيله بعد النقل لا يجد مجلدًا قديمًا فيرجع فورًا.

    يعيد {target, moved, duplicates, conflicts, env, skipped}.
    """
    base_dir = Path(base or _setting("BASE_DIR", ".") or ".")
    source = base_dir / INSTALL_KEYS_DIRNAME
    destination = Path(target) if target else keys_dir()
    report = {
        "target": str(destination),
        "moved": [],
        "duplicates": [],
        "conflicts": [],
        "env": {},
        "skipped": [],
    }
    try:
        same = source.resolve() == destination.resolve()
    except OSError:
        same = False
    if same or not source.is_dir():
        return report
    ready = []

    def _destination_ready() -> bool:
        """مجلد الوجهة يُنشأ عند أول قطعة تُنقل فعلًا — لا لمجرد الفحص."""
        if ready:
            return ready[0]
        try:
            destination.mkdir(parents=True, exist_ok=True)
            os.chmod(destination, 0o700)
            ready.append(True)
        except OSError as exc:
            logger.warning("تعذّر إنشاء مجلد المفاتيح %s: %s — المفاتيح تبقى في مكانها القديم.", destination, exc)
            ready.append(False)
        return ready[0]

    for child in sorted(source.iterdir()):
        name = child.name
        if child.is_dir():
            if name not in MIGRATED_KEY_DIRS:
                report["skipped"].append(name)
                continue
            target_dir = destination / name
            if target_dir.exists():
                report["conflicts"].append(name)
                logger.warning("مجلد %s موجود في المكانين — القديم لم يُمسّ (%s).", name, child)
                continue
            if not _destination_ready():
                report["skipped"].append(name)
                continue
            try:
                os.replace(child, target_dir)
            except OSError:
                import shutil

                shutil.copytree(child, target_dir, dirs_exist_ok=True)
                shutil.rmtree(child, ignore_errors=True)
            report["moved"].append(name)
            continue
        if not child.is_file():
            report["skipped"].append(name)
            continue
        if name not in MIGRATED_KEY_NAMES:
            report["skipped"].append(name)
            continue
        target_file = destination / name
        if target_file.exists():
            try:
                same_content = target_file.read_bytes() == child.read_bytes()
            except OSError:
                same_content = False
            if same_content:
                try:
                    child.unlink()
                except OSError:
                    pass
                report["duplicates"].append(name)
            else:
                report["conflicts"].append(name)
                logger.warning(
                    "مفتاح %s موجود في المكانين بقيمتين مختلفتين — القديم لم يُمسّ (%s). "
                    "راجعهما واختر الصحيح قبل حذف أي منهما.",
                    name,
                    child,
                )
            continue
        if not _destination_ready():
            report["skipped"].append(name)
            continue
        try:
            _move_key_file(child, target_file)
        except OSError as exc:
            logger.warning("تعذّر نقل مفتاح %s إلى %s: %s", child, target_file, exc)
            report["conflicts"].append(name)
            continue
        report["moved"].append(name)
    try:
        if source.is_dir() and not any(source.iterdir()):
            source.rmdir()
    except OSError:
        pass
    env_candidates = []
    if env_path is not None:
        env_candidates.append(Path(env_path))
    configured_env = _setting("ENV_FILE") or ""
    if configured_env:
        env_candidates.append(Path(configured_env))
    env_candidates.append(base_dir.parent / ".env")
    env_candidates.append(base_dir / ".env")
    seen = set()
    for candidate in env_candidates:
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        report["env"].update(_rewrite_env_key_paths(candidate, source, destination))
    if report["moved"] or report["env"]:
        logger.warning(
            "نُقل مجلد مفاتيح النسخ من مجلد البرنامج إلى %s (%s ملفًا) — مجلد البرنامج يُستبدل في التحديث، "
            "والمفاتيح لا تُحفظ فيه. احتفظ بنسخة من %s خارج الجهاز.",
            destination,
            len(report["moved"]),
            destination / KEY_FILE_NAME,
        )
    return report
