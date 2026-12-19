"""حزمة النسخة الكاملة: قاعدة البيانات + المرفقات + المفاتيح + الترخيص.

قبل هذه الحزمة كانت النسخة ملف ``pg_dump`` وحده: قاعدة البيانات فقط. أي
عميل يستعيدها على جهاز آخر يفتح البرنامج فيجد الفواتير والمستندات
والمرفقات مفقودة، وحقول الموظفين المشفّرة غير قابلة للفك (مفتاحها على
السيرفر القديم)، والترخيص غير موجود. النسخة كانت تبدو ناجحة وناقصة في
الوقت نفسه.

الصيغة: ملف tar واحد، ثم يُشفَّر كله بمفتاح النسخة (crypto.py) فيبقى
ملف النسخة ملفًا واحدًا كما كان. داخل الـtar:

    manifest.json     بيان الحزمة: ما شمله، وما غاب ولماذا (يُكتب آخرًا
                      حتى يعكس ما دخل الحزمة فعلًا لا ما كان مخططًا)
    database.dump     مخرَج pg_dump -Fc كما هو (يُستعاد بـpg_restore)
    media/            شجرة MEDIA_ROOT كما هي
    keys/             المفاتيح اللازمة لقراءة البيانات بعد الاستعادة
    license/          ملف الترخيص

التوافق: النسخ القديمة (نص pg_dump مباشرة داخل الملف المشفّر) تبقى
صيغة مقروءة. التمييز ببصمة ``PGDMP`` في أول النص المفكوك — لا برقم
إصدار ولا باسم ملف.

مفتاح تشفير النسخة **لا** يُضمَّن عمدًا: الحزمة مشفّرة به، فوضعه داخلها
يجعلها تُفتح بلا سر. البيان يذكر ذلك صراحة، وشاشة النسخ تنبّه العميل
إلى حفظه خارج السيرفر.

هذا الملف بلا أي اعتماد على Django: يعمل من الاختبارات، ومن أداة المالك
(erp_backup.py)، ومن سطر أوامر بلا إعدادات.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

FORMAT = "erp-v3-backup-package"
VERSION = 1
MANIFEST_NAME = "manifest.json"
DB_MEMBER = "database.dump"
MEDIA_DIR = "media"
KEYS_DIR = "keys"
LICENSE_DIR = "license"
KEYS_README = "اقرأني.txt"

# سقف عدد أعضاء الحزمة: حماية من tar مصنوع ليستهلك الذاكرة/الوقت.
MAX_MEMBERS = 500_000

KEYS_README_TEXT = """المفاتيح في هذه الحزمة
=====================

field_encryption.key
  مفتاح تشفير الحقول الحساسة (الرقم القومي، الحساب البنكي للموظفين).
  بدونه تُستعاد قاعدة البيانات لكن هذه الحقول لا تُقرأ.
  ضعه في السيرفر الجديد كملف واضبط FIELD_ENCRYPTION_KEY_FILE على مساره،
  أو ضع محتواه في FIELD_ENCRYPTION_KEY.

مفتاح تشفير النسخة الاحتياطية (BACKUP_ENCRYPTION_KEY) غير مشمول هنا عمدًا:
الحزمة نفسها مشفّرة به، فوضعه داخلها يجعلها تُفتح بلا سر. احفظ نسخة منه
خارج السيرفر (ورقة في مكان آمن أو مدير كلمات سر) — بدونه لا تُفتح النسخة
أبدًا، ولا توجد طريقة لاستعادتها.
"""


class PackageError(ValueError):
    """حزمة غير صالحة: الرسالة بالعربية وتُعرض للمستخدم كما هي."""


# ---------------------------------------------------------------------------
# أسماء آمنة داخل الحزمة
# ---------------------------------------------------------------------------


def _safe_member(name):
    """اسم عضو آمن داخل الحزمة، أو PackageError.

    المسارات المطلقة و«..» والشرطات المائلة العكسية تُرفض: الحزمة ملف
    يُنقل بين أجهزة، والاسم الخبيث داخلها لا يجوز أن يكتب خارج مجلد
    الاستخراج.
    """
    text = str(name or "").replace("\\", "/")
    if not text or text.startswith("/"):
        raise PackageError(f"اسم عضو غير صالح داخل الحزمة: {name!r}")
    path = PurePosixPath(text)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise PackageError(f"اسم عضو غير آمن داخل الحزمة: {name!r}")
    return path.as_posix()


def _media_rel(rel):
    text = str(rel or "").replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return _safe_member(f"{MEDIA_DIR}/{text}")


# ---------------------------------------------------------------------------
# جرد المرفقات
# ---------------------------------------------------------------------------


def scan_media(media_root):
    """جرد ملفات المرفقات: ([اسم نسبي, حجم], [ملاحظات]).

    الملاحظات عربية وتُعرض كما هي: ملف لا يُقرأ أو رابط رمزي لا يُتبع
    بصمت — يُذكر في البيان، فالحزمة تقول إنها ناقصة بدل أن تدّعي الكمال.
    """
    if media_root is None or not str(media_root).strip():
        return [], ["المرفقات: مجلد المرفقات (MEDIA_ROOT) غير مضبوط على هذا السيرفر — لم تُضمَّن أي مرفقات."]
    root = Path(media_root)
    try:
        if not root.exists():
            return [], [
                f"المرفقات: مجلد المرفقات غير موجود ({root}) — لم تُضمَّن أي مرفقات. "
                "لو المرفقات محفوظة في مجلد آخر، اضبط ERP_MEDIA_ROOT عليه."
            ]
        if not root.is_dir():
            return [], [f"المرفقات: مسار المرفقات ليس مجلدًا ({root})."]
    except OSError as exc:
        return [], [f"المرفقات: تعذّر الوصول إلى مجلد المرفقات ({root}): {exc}"]

    files, notes = [], []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            full = Path(dirpath) / name
            try:
                info = full.lstat()
            except OSError as exc:
                notes.append(f"المرفقات: تعذّرت قراءة «{full}» ({exc.strerror or exc}) — لم يُضمَّن.")
                continue
            if stat.S_ISLNK(info.st_mode):
                notes.append(f"المرفقات: «{full}» رابط رمزي — لم يُتبع ولم يُضمَّن.")
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                notes.append(f"المرفقات: «{full}» خارج مجلد المرفقات — لم يُضمَّن.")
                continue
            files.append((rel, info.st_size))
    return files, notes


def media_totals(files):
    return len(files), sum(size for _rel, size in files)


# ---------------------------------------------------------------------------
# بناء الحزمة
# ---------------------------------------------------------------------------


def _add_path(tar, source, arcname):
    source = Path(source)
    info = tar.gettarinfo(str(source), arcname=arcname)
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    with open(source, "rb") as handle:
        tar.addfile(info, handle)
    return info.size


def _add_bytes(tar, data, arcname):
    raw = data.encode("utf-8") if isinstance(data, str) else data
    info = tarfile.TarInfo(arcname)
    info.size = len(raw)
    info.mode = 0o600
    info.mtime = int(time.time())
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    tar.addfile(info, io.BytesIO(raw))
    return len(raw)


def build_package(
    tar_path,
    *,
    db_dump,
    media_root=None,
    media_files=None,
    media_notes=None,
    license_file=None,
    keys=None,
    database="",
    company_id=None,
    app_version="",
    notes=None,
):
    """يبني حزمة كاملة في ``tar_path`` ويعيد بيانها (dict).

    البيان يُكتب آخر عضو في الحزمة: يعكس ما دخلها فعلًا. أي مرفق يتعذّر
    ضمّه يُذكر في ``missing`` — الحزمة لا تدّعي الاكتمال كذبًا.
    """
    tar_path = Path(tar_path)
    db_dump = Path(db_dump)
    if not db_dump.is_file():
        raise PackageError(f"ملف قاعدة البيانات المراد ضمّه غير موجود: {db_dump}")

    parts = {}
    missing = list(notes or [])
    if not license_file:
        missing.append("الترخيص: لا يوجد ملف ترخيص على هذا السيرفر (ERP_LICENSE_FILE) — لم يُضمَّن أي ترخيص في الحزمة.")

    if media_files is None:
        media_files, media_notes = scan_media(media_root)
    else:
        media_notes = list(media_notes or [])
    missing.extend(media_notes)
    keys = dict(keys or {})

    tar_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(tar_path, "w", format=tarfile.PAX_FORMAT) as tar:
            db_bytes = _add_path(tar, db_dump, DB_MEMBER)
            parts["database"] = {"included": True, "member": DB_MEMBER, "files": 1, "bytes": db_bytes}

            included_media = []
            media_bytes = 0
            for rel, size in media_files:
                source = Path(media_root) / rel
                try:
                    written = _add_path(tar, source, _media_rel(rel))
                except OSError as exc:
                    missing.append(f"المرفقات: تعذّر ضمّ «{rel}» ({exc.strerror or exc}) — لم يُضمَّن.")
                    continue
                included_media.append([rel, written])
                media_bytes += written
            parts["media"] = {
                "included": True,
                "dir": f"{MEDIA_DIR}/",
                "files": len(included_media),
                "bytes": media_bytes,
                "items": included_media,
            }

            key_names = []
            key_bytes = 0
            for name, text in keys.items():
                safe = _safe_member(f"{KEYS_DIR}/{name}").split("/", 1)[1]
                key_bytes += _add_bytes(tar, text, f"{KEYS_DIR}/{safe}")
                key_names.append(safe)
            key_bytes += _add_bytes(tar, KEYS_README_TEXT, f"{KEYS_DIR}/{KEYS_README}")
            parts["keys"] = {
                "included": bool(key_names),
                "dir": f"{KEYS_DIR}/",
                "files": len(key_names),
                "bytes": key_bytes,
                "items": sorted(key_names),
            }
            if not key_names:
                missing.append(
                    "المفاتيح: مفتاح تشفير الحقول غير مضبوط على هذا السيرفر — الحقول المشفّرة "
                    "(الرقم القومي/الحساب البنكي) لن تُقرأ على جهاز آخر."
                )

            license_name = ""
            license_bytes = 0
            if license_file:
                source = Path(license_file)
                try:
                    if source.is_file():
                        license_name = source.name
                        license_bytes = _add_path(tar, source, _safe_member(f"{LICENSE_DIR}/{license_name}"))
                except OSError as exc:
                    missing.append(f"الترخيص: تعذّر ضمّ ملف الترخيص «{source}» ({exc.strerror or exc}).")
                    license_name = ""
            parts["license"] = {
                "included": bool(license_name),
                "dir": f"{LICENSE_DIR}/",
                "files": 1 if license_name else 0,
                "bytes": license_bytes,
                "name": license_name,
            }

            manifest = {
                "format": FORMAT,
                "version": VERSION,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "database": database,
                "company_id": company_id,
                "app_version": app_version,
                "parts": parts,
                "missing": missing,
                "complete": not missing,
                "backup_key_included": False,
                "notes": [
                    "مفتاح تشفير النسخة (BACKUP_ENCRYPTION_KEY) غير مشمول عمدًا: الحزمة مشفّرة به. "
                    "احفظ نسخة منه خارج السيرفر — بدونه لا تُفتح الحزمة.",
                ],
            }
            _add_bytes(tar, json.dumps(manifest, ensure_ascii=False, indent=1), MANIFEST_NAME)
    except (tarfile.TarError, OSError) as exc:
        try:
            tar_path.unlink()
        except OSError:
            pass
        raise PackageError(f"تعذّر بناء حزمة النسخة: {exc}") from exc
    return manifest


# ---------------------------------------------------------------------------
# فحص الحزمة
# ---------------------------------------------------------------------------


def _is_tar(path):
    try:
        with tarfile.open(path, "r:"):
            return True
    except (tarfile.TarError, OSError):
        return False


def read_manifest(tar_path):
    """بيان الحزمة من ملف tar — بلا استخراج أي بيانات.

    قراءة رؤوس الأعضاء فقط (tarfile يقرأ الرأس ويقفز فوق البيانات)، فلا
    يُقرأ محتوى قاعدة البيانات ولا المرفقات.
    """
    try:
        with tarfile.open(tar_path, "r:") as tar:
            member = tar.getmember(MANIFEST_NAME)
            handle = tar.extractfile(member)
            if handle is None:
                raise PackageError("بيان الحزمة غير قابل للقراءة — الحزمة تالفة.")
            raw = handle.read()
    except KeyError:
        raise PackageError(
            "الملف ليس حزمة نسخة من هذا البرنامج: لا يحتوي بيان الحزمة (manifest.json) ولا نسخة pg_dump مباشرة."
        ) from None
    except (tarfile.TarError, OSError) as exc:
        raise PackageError(f"الحزمة مقطوعة أو تالفة — تعذّرت قراءة محتواها ({exc}).") from exc
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageError(f"بيان الحزمة تالف (JSON غير صالح): {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise PackageError("الملف حزمة بصيغة أخرى غير معروفة لهذا الإصدار من البرنامج.")
    version = manifest.get("version")
    if not isinstance(version, int) or version > VERSION:
        raise PackageError(
            f"الحزمة بصيغة أحدث (إصدار {version}) من هذا البرنامج (إصدار {VERSION}) — حدّث البرنامج أولًا."
        )
    return manifest


def inspect(tar_path):
    """(البيان, المشاكل): فحص بنية الحزمة واكتمالها بلا استخراج.

    المشاكل هنا تعني «الحزمة تالفة/مقطوعة» فتُرفض. أما ما غاب وقت
    الإنشاء (ترخيص غير مضبوط مثلًا) فمذكور في ``manifest['missing']``
    ولا يمنع الاستعادة — تُعرض تحذيرًا صريحًا.
    """
    manifest = read_manifest(tar_path)
    problems = []
    try:
        with tarfile.open(tar_path, "r:") as tar:
            members = {}
            for member in tar:
                members[member.name] = member
                if len(members) > MAX_MEMBERS:
                    raise PackageError("الحزمة تحتوي عددًا غير معقول من الملفات — رُفضت.")
    except (tarfile.TarError, OSError) as exc:
        raise PackageError(f"تعذّرت قراءة الحزمة: {exc}") from exc

    parts = manifest.get("parts") or {}
    db_part = parts.get("database") or {}
    db_member = members.get(DB_MEMBER)
    if db_member is None or not db_member.isfile():
        problems.append("قاعدة البيانات (database.dump) غير موجودة داخل الحزمة.")
    elif db_part.get("bytes") and db_member.size != db_part["bytes"]:
        problems.append(f"حجم قاعدة البيانات داخل الحزمة ({db_member.size}) لا يطابق البيان ({db_part['bytes']}).")

    media_part = parts.get("media") or {}
    for item in media_part.get("items") or []:
        try:
            rel, size = item
        except (TypeError, ValueError):
            problems.append("بيان المرفقات تالف.")
            break
        name = _media_rel(rel)
        member = members.get(name)
        if member is None or not member.isfile():
            problems.append(f"مرفق مذكور في البيان وغير موجود في الحزمة: {rel}")
            break
        if member.size != size:
            problems.append(f"حجم المرفق «{rel}» لا يطابق البيان ({member.size} ≠ {size}).")
            break

    keys_part = parts.get("keys") or {}
    for name in keys_part.get("items") or []:
        if members.get(f"{KEYS_DIR}/{name}") is None:
            problems.append(f"مفتاح مذكور في البيان وغير موجود في الحزمة: {name}")
            break

    license_part = parts.get("license") or {}
    if license_part.get("included") and license_part.get("name"):
        if members.get(f"{LICENSE_DIR}/{license_part['name']}") is None:
            problems.append("ملف الترخيص مذكور في البيان وغير موجود في الحزمة.")

    return manifest, problems


def extract(tar_path, dest_dir, *, include_media=True):
    """استخراج الحزمة إلى ``dest_dir`` بأمان، وإرجاع بيانها.

    ملفات عادية ومجلدات فقط: لا روابط رمزية ولا صلبة ولا أجهزة، ولا اسم
    يخرج عن مجلد الاستخراج. الفحص قبل الاستخراج: حزمة تالفة تُرفض قبل أن
    يُكتب منها بايت واحد.
    """
    manifest, problems = inspect(tar_path)
    if problems:
        raise PackageError("حزمة النسخة غير مكتملة أو تالفة: " + " | ".join(problems))

    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    try:
        with tarfile.open(tar_path, "r:") as tar:
            for member in tar:
                if member.name == MANIFEST_NAME:
                    continue
                if not include_media and member.name.startswith(f"{MEDIA_DIR}/"):
                    continue
                if member.isdir():
                    target = (root / _safe_member(member.name)).resolve()
                    if not target.is_relative_to(root):
                        raise PackageError(f"مسار خارج مجلد الاستخراج: {member.name}")
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    raise PackageError(f"الحزمة تحتوي عضوًا غير مدعوم (رابط أو جهاز): {member.name}")
                target = (root / _safe_member(member.name)).resolve()
                if not target.is_relative_to(root):
                    raise PackageError(f"مسار خارج مجلد الاستخراج: {member.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    raise PackageError(f"تعذّرت قراءة «{member.name}» من الحزمة.")
                with source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out)
    except (tarfile.TarError, OSError) as exc:
        raise PackageError(f"تعذّر استخراج الحزمة: {exc}") from exc
    return manifest


# ---------------------------------------------------------------------------
# ملخص للواجهة
# ---------------------------------------------------------------------------


def payload_bytes(manifest):
    """حجم ما سيُستخرج من الحزمة بالبايت (قاعدة + مرفقات + مفاتيح + ترخيص)."""
    total = 0
    for part in (manifest.get("parts") or {}).values():
        if isinstance(part, dict):
            total += int(part.get("bytes") or 0)
    return total


def summary(manifest):
    """ملخص الحزمة كما تعرضه شاشة النسخ (JSON صغير، بلا قوائم الملفات)."""
    parts = manifest.get("parts") or {}
    out_parts = {}
    for name, part in parts.items():
        if not isinstance(part, dict):
            continue
        out_parts[name] = {
            "included": bool(part.get("included")),
            "files": int(part.get("files") or 0),
            "bytes": int(part.get("bytes") or 0),
        }
    missing = [str(item) for item in (manifest.get("missing") or []) if str(item).strip()]
    return {
        "format": manifest.get("format") or FORMAT,
        "version": manifest.get("version") or VERSION,
        "created_at": manifest.get("created_at"),
        "complete": bool(manifest.get("complete")) and not missing,
        "parts": out_parts,
        "missing": missing,
        "backup_key_included": bool(manifest.get("backup_key_included")),
        "notes": [str(item) for item in (manifest.get("notes") or [])],
    }


def warning_text(summary_dict):
    """نص التحذير الصريح للعميل، أو None لو الحزمة كاملة.

    «ممنوع تعدّي بصمت»: كل جزء ناقص يُسمّى باسمه وبما يعنيه عند الاستعادة.
    """
    if not summary_dict:
        return None
    missing = summary_dict.get("missing") or []
    if not missing:
        return None
    lines = [
        "تحذير: هذه النسخة غير مكتملة — ليست كل ما تحتاجه لاستعادة كاملة.",
        *[f"• {item}" for item in missing],
    ]
    return "\n".join(lines)
