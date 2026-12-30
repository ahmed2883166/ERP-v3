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
   مجلد المفاتيح `BASE_DIR/keys` — **خارج** مجلد النسخ الاحتياطية، بجوار
   مفتاح النسخة نفسه (backup/crypto.py). كان الافتراضي سابقًا
   `BACKUP_DIR/field_encryption.key`: مجلد النسخ هو ما يُنسخ إلى قرص آخر
   أو سحابة، فمفتاح فك الرقم القومي والحساب البنكي يسافر مع النسخ المشفّرة
   نفسها — وهو ما يمنعه assert_key_outside_backups على مفتاح النسخة.
   المفتاح يبقى داخل الحزمة (داخل الأرشيف المشفّر) حتى تُستعاد على جهاز آخر.
5. التثبيتات القائمة: المفتاح القديم داخل BACKUP_DIR يُنقل تلقائيًا مرة
   واحدة إلى مكانه الجديد بنفس قيمته، فلا يفقد تثبيت قائم فك حقوله.
4. مفتاح البيئة يخالف مفتاح الملف: في الإنتاج (DEBUG=false) يتوقف التشغيل
   بـImproperlyConfigured يسمّي المسارين — بيانات مشفرة بمفتاح آخر لا تُفك،
   والاستمرار بمفتاح مخالف فقدان صامت. في التطوير يُستخدم مفتاح البيئة
   ويُسجَّل تحذير.
"""

from __future__ import annotations

import logging
import os
import stat
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

KEY_FILENAME = "field_encryption.key"
# نفس مجلد مفاتيح مفتاح النسخة (backup/crypto.py): مفاتيح خارج مجلد النسخ.
KEY_DIR_NAME = "keys"


def _backup_dir_key_path() -> Path:
    """المسار القديم (حتى ٢٥/١٢/٢٠٢٦): داخل مجلد النسخ — للتوافق والنقل فقط."""
    from django.conf import settings

    backup_dir = getattr(settings, "BACKUP_DIR", "") or ""
    base = Path(backup_dir) if backup_dir else Path(settings.BASE_DIR) / "backups"
    return base / KEY_FILENAME


def key_file_path(configured_path: str = "") -> Path:
    """مسار ملف المفتاح: FIELD_ENCRYPTION_KEY_FILE أو BASE_DIR/keys/field_encryption.key."""
    from django.conf import settings

    explicit = (configured_path or getattr(settings, "FIELD_ENCRYPTION_KEY_FILE", "") or "").strip()
    if explicit:
        return Path(explicit)
    # نفس مجلد مفتاح النسخ: خارج مجلد البرنامج (backup.crypto.keys_dir)،
    # فالتحديث الذي يستبدل مجلد البرنامج لا يمحو مفتاح الحقول.
    from backup.crypto import keys_dir

    return keys_dir() / KEY_FILENAME


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:  # pragma: no cover - منصة لا تدعم chmod
        logger.warning("تعذّر ضبط صلاحية ملف مفتاح الحقول %s على 0600.", path)


def _move_file(src: Path, dst: Path) -> None:
    """نقل ملف عبر أقراص مختلفة أيضًا — os.replace وحده يفشل هناك.

    EXDEV على لينكس و«خطأ ١٧» على ويندوز حين يكون مجلد النسخ على قرص آخر
    (D: مثلًا) والبرنامج على C:. النقل هنا نسخ مُتحقَّق ثم حذف الأصل، فلا
    يبقى المفتاح في مكانين ولا يضيع إن انقطع النسخ.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, dst)
        return
    except OSError:
        pass
    data = src.read_bytes()
    with open(dst, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    if dst.read_bytes() != data:
        raise OSError("نسخة المفتاح المنقولة لا تطابق الأصل")
    _chmod_private(dst)
    src.unlink()


def previous_keys_setting() -> str:
    """قيمة FIELD_ENCRYPTION_KEY_PREVIOUS كما ضبطها المشغّل (مفاتيح بفاصلة)."""
    from django.conf import settings

    value = getattr(settings, "FIELD_ENCRYPTION_KEY_PREVIOUS", "") or ""
    if not value:
        value = os.environ.get("FIELD_ENCRYPTION_KEY_PREVIOUS", "")
    return str(value).strip()


def _previous_has(previous: str, key: str) -> bool:
    """هل المفتاح ضمن مفاتيح FIELD_ENCRYPTION_KEY_PREVIOUS المفصولة بفاصلة؟"""
    return bool(key) and key in {part.strip() for part in (previous or "").split(",") if part.strip()}


def _console_only(line: str) -> bool:
    """يطبع سطرًا للمشغّل على الكونسول وحده — لا لوج ولا ملف.

    السطر الجاهز فيه قيمة المفتاح نفسه، والمفتاح ما ينفعش يروح لأي مكان
    بيتحفظ: لا ملف لوج، ولا سجل تدقيق، ولا رد API. الكونسول الحقيقي (tty)
    هو المكان الوحيد؛ ولو الخرج محوَّل لملف (خدمة أو حزمة بتشغّل الخلفية
    في الخلفية) ما نطبعش، واللوج يقول للمشغّل إزاي يشوفه.
    """
    stream = sys.stderr
    try:
        if stream is None or not stream.isatty():
            return False
        print(line, file=stream)
        return True
    except (AttributeError, OSError, ValueError):  # pragma: no cover - كونسول غريب
        return False


def _adopt_legacy_key_file(key_path: Path) -> Path:
    """يُخرج مفتاح الحقول من مجلد النسخ إلى مكانه الجديد بلا فقدان قيمته.

    - مفتاح جديد موجود والقديم مفقود: لا شيء.
    - القديم فقط: يُنقل كما هو (نفس المفتاح) فيبقى فك الحقول ممكنًا.
    - الاثنان بنفس القيمة: القديم نسخة مكررة داخل مجلد النسخ → يُحذف.
    - الاثنان بقيمتين مختلفتين: لا حذف ولا نقل على عمى؛ يُستخدم الجديد
      ويُحذَّر بصراحة، ويُطبع للمشغّل سطر جاهز
      `FIELD_ENCRYPTION_KEY_PREVIOUS=<المفتاح القديم>` على الكونسول وحده
      (المفتاح ما يتحفظش في لوج ولا تدقيق ولا API). ولو المضبوط أصلًا هو
      نفس المفتاح القديم فالرسالة تصير «الإعداد صح — انقل الملف القديم».
    - فشل النقل (صلاحية/قرص): يُقرأ من مكانه القديم مع تحذير.
    """
    legacy = _backup_dir_key_path()
    try:
        if legacy.resolve() == key_path.resolve():
            return key_path
    except OSError:
        return key_path
    if not legacy.is_file():
        return key_path
    legacy_key = _read_key_file(legacy)
    current = _read_key_file(key_path)
    if current and legacy_key and current != legacy_key:
        # المشغّل واقف قدام مفتاحين ومش عارف يكتب إيه. السطر الجاهز بالقيمة
        # القديمة هو المطلوب — على الكونسول وحده، لأنه فيه المفتاح نفسه.
        previous = previous_keys_setting()
        if _previous_has(previous, legacy_key):
            logger.warning(
                "مفتاحان مختلفان لتشفير الحقول، وFIELD_ENCRYPTION_KEY_PREVIOUS مضبوط على مفتاح "
                "%s — الإعداد صح: الحقول المشفّرة بالمفتاح القديم تُقرأ. الملف القديم لسه موجود "
                "جوه مجلد النسخ (%s)؛ انقله أو احذفه بعد التأكد.",
                legacy,
                legacy,
            )
            return key_path
        if previous:
            logger.warning(
                "FIELD_ENCRYPTION_KEY_PREVIOUS مضبوط لكنه لا يطابق مفتاح الملف القديم (%s) — "
                "الحقول المشفّرة بذلك المفتاح لن تُفك. صحّح القيمة، أو انقل الملف القديم بعيدًا.",
                legacy,
            )
        else:
            logger.warning(
                "مفتاحان مختلفان لتشفير الحقول: %s هو المستخدم، و%s مفتاح قديم داخل مجلد النسخ — "
                "لم يُحذف أي منهما. راجع أيهما الصحيح ثم انقل القديم إلى FIELD_ENCRYPTION_KEY_PREVIOUS.",
                key_path,
                legacy,
            )
        if not _console_only(f"FIELD_ENCRYPTION_KEY_PREVIOUS={legacy_key}"):
            logger.warning(
                "السطر الجاهز بالقيمة القديمة (FIELD_ENCRYPTION_KEY_PREVIOUS=...) ما اطبعش لأن "
                "الخرج محوَّل لملف — والمفتاح ما ينفعش يتحفظ في ملف. شغّل البرنامج من كونسول "
                "لعرضه، أو خد القيمة من ملف المفتاح القديم %s بنفسك.",
                legacy,
            )
        return key_path
    if current:
        try:
            legacy.unlink()
            logger.warning("حُذفت نسخة مكررة من مفتاح الحقول كانت داخل مجلد النسخ: %s", legacy)
        except OSError:
            logger.warning("تعذّر حذف نسخة مكررة من مفتاح الحقول داخل مجلد النسخ: %s", legacy)
        return key_path
    try:
        _move_file(legacy, key_path)
        logger.warning(
            "نُقل مفتاح تشفير الحقول من مجلد النسخ إلى %s — المفتاح لم يبقَ بجوار النسخ الاحتياطية.",
            key_path,
        )
        return key_path
    except OSError:
        # عملية أخرى (خدمة تانية بتشتغل في نفس اللحظة) قد تكون نقلته قبلنا:
        # لو المفتاح بقى موجود في المكان الجديد نستخدمه ولا نولّد مفتاحًا
        # ثانيًا في المكان القديم — مفتاحان يعني حقولًا لا تُفك لاحقًا.
        if _read_key_file(key_path):
            return key_path
        logger.warning(
            "تعذّر نقل مفتاح تشفير الحقول من %s إلى %s — ما زال يُقرأ من مكانه القديم؛ انقله يدويًا.",
            legacy,
            key_path,
        )
        return legacy


def _read_key_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_key_file(path: Path, key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # يُكتب الملف ثم تُضبط صلاحيته: القراءة للمالك وحده.
    path.write_text(key + "\n", encoding="utf-8")
    _chmod_private(path)


def resolve_field_encryption_key(configured: str = "", *, path: Path | None = None) -> tuple[str, str]:
    """يعيد (المفتاح، مصدره). المصدر: env أو file أو generated.

    لا يرمي استثناءً في التطوير؛ يرمي في الإنتاج عند تعارض مفتاح البيئة
    مع مفتاح الملف.
    """
    configured = (configured or "").strip()
    from django.conf import settings

    explicit_path = (getattr(settings, "FIELD_ENCRYPTION_KEY_FILE", "") or "").strip()
    key_path = path or key_file_path()
    if path is None and not explicit_path:
        # المسار الافتراضي: التثبيتات القائمة ما زالت تحمل المفتاح داخل مجلد
        # النسخ — يُنقل الآن مرة واحدة، فلا يبقى مفتاح فك الحقول بجوار النسخ.
        key_path = _adopt_legacy_key_file(key_path)
    elif explicit_path:
        from backup.crypto import backup_dirs

        try:
            resolved = key_path.resolve()
            inside = any(resolved == d or d in resolved.parents for d in backup_dirs())
        except OSError:
            inside = False
        if inside:
            logger.warning(
                "ملف مفتاح الحقول (%s) داخل مجلد النسخ: أي نسخة من المجلد تحمل المفتاح مع النسخ "
                "المشفّرة. انقله خارج مجلد النسخ وحدّث FIELD_ENCRYPTION_KEY_FILE.",
                key_path,
            )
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
