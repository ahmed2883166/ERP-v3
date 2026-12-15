"""مفتاح تشفير الحقول: يُولَّد مرة واحدة ويُحفظ مع النسخ الاحتياطية.

المشكلة التي يحلها هذا الملف: FIELD_ENCRYPTION_KEY كان متغير بيئة فقط. فإن
غاب، إما توقف التشغيل (إنتاج) أو اشتُق مفتاح من SECRET_KEY (تطوير). وفي
الحالتين، إعادة تثبيت فوق قاعدة بيانات قائمة بمفتاح جديد تجعل الرقم القومي
والحساب البنكي غير قابلين للفك — فقدان صامت لا يظهر إلا عند أول قراءة.

القواعد هنا:

1. مفتاح صريح في البيئة (FIELD_ENCRYPTION_KEY) له الأولوية دائمًا.
2. لا مفتاح في البيئة وملف مفتاح موجود: يُقرأ الملف ولا يُولَّد غيره أبدًا،
   فإعادة التثبيت فوق قاعدة قائمة تستخدم نفس المفتاح.
3. لا مفتاح ولا ملف: يُولَّد مفتاح جديد ويُكتب في ملف بصلاحية ٠٦٠٠ داخل
   مجلد النسخ الاحتياطية نفسه (BACKUP_DIR)، فينتقل مع النسخ ويُستعاد معها.
4. مفتاح البيئة يخالف مفتاح الملف: في الإنتاج (DEBUG=false) يتوقف التشغيل
   بـImproperlyConfigured يسمّي المسارين — بيانات مشفرة بمفتاح آخر لا تُفك،
   والاستمرار بمفتاح مخالف فقدان صامت. في التطوير يُستخدم مفتاح البيئة
   ويُسجَّل تحذير.
"""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

KEY_FILENAME = "field_encryption.key"


def key_file_path(configured_path: str = "") -> Path:
    """مسار ملف المفتاح: FIELD_ENCRYPTION_KEY_FILE أو BACKUP_DIR/field_encryption.key."""
    from django.conf import settings

    explicit = (configured_path or getattr(settings, "FIELD_ENCRYPTION_KEY_FILE", "") or "").strip()
    if explicit:
        return Path(explicit)
    backup_dir = getattr(settings, "BACKUP_DIR", "") or ""
    base = Path(backup_dir) if backup_dir else Path(settings.BASE_DIR) / "backups"
    return base / KEY_FILENAME


def _read_key_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_key_file(path: Path, key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # يُكتب الملف ثم تُضبط صلاحيته: القراءة للمالك وحده.
    path.write_text(key + "\n", encoding="utf-8")
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:  # pragma: no cover - منصة لا تدعم chmod
        logger.warning("تعذّر ضبط صلاحية ملف مفتاح الحقول %s على 0600.", path)


def resolve_field_encryption_key(configured: str = "", *, path: Path | None = None) -> tuple[str, str]:
    """يعيد (المفتاح، مصدره). المصدر: env أو file أو generated.

    لا يرمي استثناءً في التطوير؛ يرمي في الإنتاج عند تعارض مفتاح البيئة
    مع مفتاح الملف.
    """
    configured = (configured or "").strip()
    key_path = path or key_file_path()
    file_key = _read_key_file(key_path)

    if configured:
        if file_key and file_key != configured:
            # مفتاحان مختلفان: أحدهما سيفشل في فك ما شفّره الآخر. في الإنتاج
            # نتوقف بدل أن نُقلع على مفتاح مخالف — الفشل هنا صريح وأرخص بكثير
            # من اكتشاف أن الرقم القومي والحساب البنكي لا يُقرآن بعد شهور.
            from django.conf import settings

            if not getattr(settings, "DEBUG", False):
                raise ImproperlyConfigured(
                    "مفتاح FIELD_ENCRYPTION_KEY في البيئة يخالف المفتاح المحفوظ في "
                    f"{key_path}. التشغيل متوقف حتى يُحسم المفتاح الصحيح: البيانات "
                    "المشفرة بالمفتاح الآخر لن تُفك. راجع المفتاح المستخدم قبل أي "
                    "إعادة تثبيت (النسخة الاحتياطية تحمل المفتاح الصحيح)، ثم اضبط "
                    "FIELD_ENCRYPTION_KEY على المفتاح الموجود في الملف أو "
                    "FIELD_ENCRYPTION_KEY_FILE على المسار الصحيح."
                )
            # التطوير: مفتاح البيئة هو قرار المشغّل الصريح، والملف لا يُعدَّل.
            logger.warning(
                "مفتاح FIELD_ENCRYPTION_KEY في البيئة يخالف المفتاح المحفوظ في %s — "
                "المستخدم هو مفتاح البيئة، والملف لم يُعدَّل. إن كانت الحقول المشفرة "
                "قيمًا فارغة عند القراءة فالملف هو الصحيح.",
                key_path,
            )
        elif not file_key:
            # المفتاح صريح في البيئة: يُحفظ مع النسخ حتى يُستعاد به على تثبيت آخر.
            try:
                _write_key_file(key_path, configured)
                logger.info("حُفظ مفتاح تشفير الحقول مع النسخ الاحتياطية في %s.", key_path)
            except OSError:
                logger.warning("تعذّر حفظ مفتاح تشفير الحقول في %s — احتفظ به يدويًا.", key_path)
        return configured, "env"

    if file_key:
        return file_key, "file"

    from cryptography.fernet import Fernet

    generated = Fernet.generate_key().decode()
    try:
        _write_key_file(key_path, generated)
    except OSError as exc:
        raise ImproperlyConfigured(
            f"لا يوجد مفتاح تشفير للحقول وتعذّر توليد ملف مفتاح في {key_path} ({exc}). "
            "اضبط FIELD_ENCRYPTION_KEY أو FIELD_ENCRYPTION_KEY_FILE بمسار قابل للكتابة."
        ) from exc
    logger.warning(
        "وُلّد مفتاح تشفير حقول جديد وحُفظ في %s — انسخه مع النسخ الاحتياطية: بدونه لا يمكن فك "
        "الرقم القومي والحساب البنكي في أي نسخة.",
        key_path,
    )
    return generated, "generated"
