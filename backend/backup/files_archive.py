"""أرشيف مرفقات مشفّر بجوار نسخ قاعدة البيانات.

المشكلة: النسخة المجدولة كانت `pg_dump` فقط. المرفقات (فواتير، شعارات،
مستندات) لا تدخل أي نسخة، فاستعادة قاعدة بيانات على جهاز آخر تُرجع شركة
بلا مستنداتها.

القواعد هنا:
  * الأرشيف يُكتب في `BACKUP_DIR` نفسه (نفس مكان نسخ القاعدة، ويقرأه الاسترجاع).
  * مشفّر بنفس مفتاح النسخ (`BACKUP_ENCRYPTION_KEY`) — نسخة مشفّرة فقط.
  * **لا يغيّر صيغة نسخ القاعدة**: ملف مستقل، والنسخ القديمة تُقرأ كما هي.
  * **تخطي بلا تغيير**: لو لم تتغيّر قائمة الملفات (اسم/حجم/تاريخ) لا يُكتب
    أرشيف جديد — الأيام الهادية بتكلف صفر.
  * **سقف حجم**: فوق `BACKUP_FILES_MAX_BYTES` يصبح الأرشيف أسبوعيًا تلقائيًا
    (يوم `BACKUP_FILES_WEEKLY_WEEKDAY`)، مع تحذير في السجل.
  * **تدوير مقترن**: عدد الأرشيفات المحفوظة يتبع تدوير نسخ القاعدة (`AUTO_BACKUP_KEEP`)
    ما لم يُضبط `BACKUP_FILES_KEEP` صراحةً — فاستعادة نسخة قاعدة من يوم معيّن
    تجد أرشيف ملفات نفس اليوم. القاعدة: أرشيف الملفات لا يُقلَّم أكتر من نسخ القاعدة.
  * **الروابط الرمزية تُتخطى**: رابط داخل MEDIA_ROOT يشير لبره ما بيتأرشفش بمحتواه.

ملاحظة إصدار: **المفاتيح مش جوّه الأرشيف**. استرجاع الأرشيف على جهاز جديد
محتاج مفتاح النسخ (`BACKUP_ENCRYPTION_KEY` أو ملف المفتاح) من برّه النسخة —
الأرشيف مشفّر والمفتاح مش بداخله، وده مقصود.
  * **أرشيف واحد للنظام كله**: MEDIA_ROOT مشترك، فمفيش تقسيم لكل شركة (مقصود
    حاليًا؛ عزل مرفقات الشركات تغيير تصميم مؤجل). عشان كده الدوال هنا بلا `company`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tarfile
import time
import tempfile
from datetime import datetime
from pathlib import Path, PureWindowsPath

from django.conf import settings
from django.utils import timezone

from . import crypto

logger = logging.getLogger(__name__)

FILES_PREFIX = "erp-v3-files-"
FILES_SUFFIX = ".tar.gz.enc"
LAST_NAME = FILES_PREFIX + "last.json"

DEFAULT_KEEP = 3
DEFAULT_MAX_BYTES = 2 * 1024**3  # ٢ جيجا
DEFAULT_WEEKLY_WEEKDAY = 6  # الأحد (Python: الاثنين = 0)


class FilesArchiveError(Exception):
    """خطأ مقروء بالعربية في أرشيف المرفقات."""


def _setting_int(name: str, default: int) -> int:
    value = getattr(settings, name, None)
    try:
        return int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _database_keep() -> int:
    """عدد نسخ القاعدة المحفوظة (تدوير services) — استيراد مؤجّل تفاديًا للدورة."""
    try:
        from . import services  # noqa: PLC0415

        return max(1, int(getattr(services, "AUTO_BACKUP_KEEP", DEFAULT_KEEP)))
    except Exception:  # noqa: BLE001 — غياب الإعداد لا يمنع الأرشيف
        return DEFAULT_KEEP


def files_keep() -> int:
    """عدد الأرشيفات المحفوظة.

    مضبوط صراحةً => يُحترم. غير مضبوط => يتبع تدوير نسخ القاعدة، حتى لا تبقى
    نسخة قاعدة بلا أرشيف ملفات يقابلها (الاستعادة تحتاج الاثنين).
    """
    explicit = _setting_int("BACKUP_FILES_KEEP", 0)
    if explicit > 0:
        return explicit
    return max(1, _database_keep())


def files_max_bytes() -> int:
    return max(0, _setting_int("BACKUP_FILES_MAX_BYTES", DEFAULT_MAX_BYTES))


def files_weekly_weekday() -> int:
    return _setting_int("BACKUP_FILES_WEEKLY_WEEKDAY", DEFAULT_WEEKLY_WEEKDAY) % 7


def media_root() -> Path:
    """مجلد المرفقات الفعلي لهذا التشغيل (يضبطه المشغّل في وضع الحزمة)."""
    return Path(settings.MEDIA_ROOT)


def backups_dir() -> Path:
    configured = getattr(settings, "BACKUP_DIR", "") or ""
    base = Path(configured) if configured else Path(settings.BASE_DIR) / "backups"
    base.mkdir(parents=True, exist_ok=True)
    return base


def iter_media_files(root: Path):
    """ملفات عادية فقط، وكلها داخل `root` فعليًا.

    الروابط الرمزية تُتخطى: رابط داخل MEDIA_ROOT يشير لبره كان يتأرشف
    بمحتواه، فيخرج الأرشيف عن نطاق البرنامج (وقد يحمل ملفات نظام أو
    أسرارًا خارج مجلد المرفقات). على ويندوز مجلد junction بيرجّع False من
    `is_symlink()` لكن `rglob` بيدخل جواه، فبنفحص المسار المحلول لكل ملف
    ونرفض أي مسار برّه الجذر.
    """
    if not root.is_dir():
        return
    try:
        root_resolved = root.resolve()
    except OSError:
        return
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved != root_resolved and root_resolved not in resolved.parents:
            logger.warning("تخطّي ملف مرفقات خارج مجلد المرفقات: %s", path)
            continue
        yield path


def media_manifest(root: Path) -> tuple[str, int]:
    """بصمة قائمة الملفات وحجمها الكلي: اسم + حجم + تاريخ التعديل لكل ملف."""
    digest = hashlib.sha256()
    total = 0
    if not root.is_dir():
        return digest.hexdigest(), 0
    for path in iter_media_files(root):
        try:
            stat = path.stat()
        except OSError:
            continue
        total += stat.st_size
        relative = path.relative_to(root).as_posix()
        digest.update(f"{relative}|{stat.st_size}|{int(stat.st_mtime)}".encode())
    return digest.hexdigest(), total


def _read_last(directory: Path) -> dict:
    path = directory / LAST_NAME
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_last(directory: Path, payload: dict) -> None:
    try:
        (directory / LAST_NAME).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:  # لا يفشل الأرشيف بسبب ملف وصف
        logger.warning("تعذّر كتابة ملف وصف أرشيف المرفقات: %s", exc)


def list_files_archives() -> list[Path]:
    directory = backups_dir()
    archives = [path for path in directory.glob(FILES_PREFIX + "*" + FILES_SUFFIX) if path.is_file()]
    # الترتيب بزمن الكتابة لا بالاسم: لاحقة "-2" تجعل ترتيب النص يخالف ترتيب الزمن.
    return sorted(archives, key=lambda path: (path.stat().st_mtime, path.name), reverse=True)


def prune_files_archives(keep: int | None = None) -> int:
    keep = files_keep() if keep is None else max(1, keep)
    removed = 0
    for path in list_files_archives()[keep:]:
        try:
            path.unlink()
            removed += 1
        except OSError as exc:
            logger.warning("تعذّر حذف أرشيف مرفقات قديم %s: %s", path, exc)
    return removed


def cleanup_stale_workdirs(directory: Path | None = None, older_than_hours: int = 24) -> int:
    """حذف مجلدات العمل المؤقتة `.erp-v3-files-*` الأقدم من يوم.

    مجلد العمل بيتشال في `finally`، لكن انقطاع العملية (أو إغلاق ويندوز)
    بيسيبه، فتتراكم نسخ صريحة من المرفقات في مجلد النسخ نفسه.
    """
    base = Path(directory) if directory else backups_dir()
    if not base.exists():
        return 0
    cutoff = time.time() - (max(1, older_than_hours) * 3600)
    removed = 0
    for work in base.glob(".erp-v3-files-*"):
        try:
            if work.is_dir() and work.stat().st_mtime < cutoff:
                shutil.rmtree(work, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def create_files_archive(*, force: bool = False, now=None) -> dict:
    """يكتب أرشيف المرفقات المشفّر أو يتخطى بلا تغيير.

    لا يرفع استثناءًا لحالة «لا تغيير» أو السقف؛ فشل الكتابة يرفع
    FilesArchiveError ليقرر المستدعي (نوصي: تحذير في السجل، لا إفشال نسخة القاعدة).
    """
    root = media_root()
    directory = backups_dir()
    cleanup_stale_workdirs(directory)
    manifest, total = media_manifest(root)
    if total == 0:
        return {"ok": True, "skipped": True, "reason": "لا توجد مرفقات بعد", "total_bytes": 0}

    last = _read_last(directory)
    if not force and last.get("manifest") == manifest and last.get("filename"):
        return {
            "ok": True,
            "skipped": True,
            "reason": "لا تغيير في المرفقات منذ آخر أرشيف",
            "total_bytes": total,
            "filename": last.get("filename"),
        }

    moment = now or timezone.localtime()
    cap = files_max_bytes()
    if cap and total > cap and not force:
        weekday = files_weekly_weekday()
        if moment.weekday() != weekday:
            logger.warning(
                "المرفقات %s بايت وأكبر من السقف %s — الأرشيف الكامل أسبوعيًا فقط (يوم %s).",
                total,
                cap,
                weekday,
            )
            return {
                "ok": True,
                "skipped": True,
                "reason": "المرفقات فوق السقف — النسخة الكاملة أسبوعية",
                "total_bytes": total,
            }
        logger.warning("المرفقات %s بايت وأكبر من السقف %s — أرشيف أسبوعي.", total, cap)

    stamp = moment.strftime("%Y%m%d-%H%M%S")
    filename = f"{FILES_PREFIX}{stamp}{FILES_SUFFIX}"
    target = directory / filename
    suffix = 2
    while target.exists():
        filename = f"{FILES_PREFIX}{stamp}-{suffix}{FILES_SUFFIX}"
        target = directory / filename
        suffix += 1

    key, _keys = crypto.load_keys()
    work = Path(tempfile.mkdtemp(prefix=".erp-v3-files-", dir=directory))
    skipped = []
    try:
        plain = work / "media.tar.gz"
        with tarfile.open(plain, "w:gz") as archive:
            for path in iter_media_files(root):
                try:
                    archive.add(path, arcname=path.relative_to(root).as_posix())
                except OSError as exc:
                    # ملف مفتوح في Word/PDF على ويندوز بيرفع PermissionError
                    # ويفشل الأرشيف كله — يُتخطى ويُسجَّل بدل ما نضيّع اليوم.
                    skipped.append(path.relative_to(root).as_posix())
                    logger.warning("تخطّي ملف مقفول في أرشيف المرفقات %s: %s", path, exc)
        crypto.encrypt_file(plain, target, key)
    except (OSError, tarfile.TarError, crypto.BackupCryptoError) as exc:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise FilesArchiveError(f"فشل إنشاء أرشيف المرفقات: {exc}") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)

    _write_last(
        directory,
        {
            "manifest": manifest,
            "total_bytes": total,
            "filename": filename,
            "created_at": moment.isoformat(),
        },
    )
    size_bytes = target.stat().st_size
    prune_files_archives()
    logger.info("أرشيف مرفقات مشفّر: %s (%s بايت)", filename, size_bytes)
    return {
        "ok": True,
        "skipped": False,
        "filename": filename,
        "size_bytes": size_bytes,
        "total_bytes": total,
        "skipped_files": skipped,
    }


def unsafe_member_name(name: str) -> bool:
    """اسم عضو في الأرشيف غير آمن للاستخراج؟

    رفض `startswith("/")` و`..` مش كفاية: على ويندوز عضو اسمه "C:/evil"
    بيرجّع مسارًا مطلقًا ويكتب برّه المجلد المستهدف، والشرطة الخلفية تفصل
    مسارًا كاملًا. الفحص بيتم بصيغتين (POSIX وويندوز) فما يتغيّرش حسب
    المنصة اللي بيشتغل عليها البرنامج.
    """
    if not name or name.startswith("/") or "\\" in name:
        return True
    candidate = Path(name)
    if ".." in candidate.parts or candidate.is_absolute() or candidate.drive:
        return True
    windows = PureWindowsPath(name)
    return bool(windows.drive) or windows.is_absolute()


def restore_files(archive: Path, target: Path, *, force: bool = False) -> dict:
    """فك أرشيف المرفقات إلى مجلد. يرفض أي مسار يخرج عن المجلد."""
    archive = Path(archive)
    if not archive.is_file():
        raise FilesArchiveError(f"ملف الأرشيف غير موجود: {archive}")
    target = Path(target)
    if target.exists() and any(target.iterdir()) and not force:
        raise FilesArchiveError(f"المجلد المستهدف ليس فاضيًا: {target} — استخدم --force للكتابة فوقه")
    target.mkdir(parents=True, exist_ok=True)
    _current, keys = crypto.load_keys()
    work = Path(tempfile.mkdtemp(prefix=".erp-v3-restore-"))
    restored = 0
    try:
        plain = work / "media.tar.gz"
        if crypto.is_encrypted_file(archive):
            crypto.decrypt_file(archive, plain, keys)
        else:
            shutil.copyfile(archive, plain)
        with tarfile.open(plain, "r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                name = member.name
                if unsafe_member_name(name):
                    raise FilesArchiveError(f"مسار غير آمن داخل الأرشيف: {name}")
                destination = target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    continue
                with source, destination.open("wb") as handle:
                    shutil.copyfileobj(source, handle)
                restored += 1
    except (OSError, tarfile.TarError, crypto.BackupCryptoError) as exc:
        if isinstance(exc, FilesArchiveError):
            raise
        raise FilesArchiveError(f"فشل استخراج أرشيف المرفقات: {exc}") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # السطر ده كان ناقصًا في الملف المستلَم: الدالة كانت ترجّع None والاختبارات
    # الجاهزة بتقرا restored["restored"].
    return {"ok": True, "restored": restored, "target": str(target)}


def nearest_archive(when=None) -> dict:
    """أقرب أرشيف ملفات لنسخة قاعدة اتسترجعت — للعرض فقط، مفيش كتابة ولا فك تشفير.

    الغرض: بعد استرجاع قاعدة البيانات نعرض للمستخدم أرشيف المرفقات اللي
    يقابل نفس اللحظة، وهو اللي يقرر يسترجعها بنفسه. الدالة دي مقصود إنها
    لا تلمس MEDIA_ROOT ولا تفتح الأرشيف.
    """
    archives = list_files_archives()
    if not archives:
        return {
            "available": False,
            "filename": None,
            "size_bytes": None,
            "created_at": None,
            "delta_minutes": None,
            "note": "لا يوجد أرشيف مرفقات محفوظ بعد — الاسترجاع هيرجّع القاعدة بلا مستنداتها.",
        }
    reference = when or timezone.now()
    if timezone.is_naive(reference):
        reference = timezone.make_aware(reference)
    best = None
    for path in archives:
        try:
            stat = path.stat()
        except OSError:
            continue
        created = timezone.make_aware(datetime.fromtimestamp(stat.st_mtime))
        delta = int((created - reference).total_seconds() // 60)
        if best is None or abs(delta) < abs(best[1]):
            best = (path, delta, stat.st_size, created)
    if best is None:
        return {
            "available": False,
            "filename": None,
            "size_bytes": None,
            "created_at": None,
            "delta_minutes": None,
            "note": "تعذّر قراءة ملفات الأرشيف من مجلد النسخ.",
        }
    path, delta, size_bytes, created = best
    if delta > 0:
        note = f"الأرشيف أحدث من نسخة القاعدة بـ {delta} دقيقة — ممكن يحتوي ملفات أحدث من اللقطة."
    elif delta == 0:
        note = "الأرشيف في نفس دقيقة نسخة القاعدة."
    else:
        note = f"الأرشيف أقدم من نسخة القاعدة بـ {abs(delta)} دقيقة."
    return {
        "available": True,
        "filename": path.name,
        "size_bytes": size_bytes,
        "created_at": created.isoformat(),
        "delta_minutes": delta,
        "note": note,
    }
