#!/usr/bin/env python3
"""تحديث تثبيت ERP-v3 والرجوع لإصدار سابق — بلا فقدان بيانات العميل.

المشكلة التي يحلها هذا الملف:
  تسليم إصدار جديد كان يعني استبدال مجلد البرنامج. الاستبدال يمسح `.env`
  (أسرار التشفير)، والترخيص، والمرفقات، والنسخ الاحتياطية المكتوبة داخل
  المجلد — أي فقدان بيانات العميل عند أول تحديث.

القاعدة هنا:
  * **الكود يتغيّر، وبيانات العميل لا تُلمس.** `.env` والترخيص والمرفقات
    والنسخ والسجلات خارج ما يُستبدل، وخارج ما يُنسخ في لقطة الإصدار.
  * **قبل أي تغيير: لقطة كاملة للإصدار الحالي** (الكود + `.env` + الترخيص)
    في مجلد إصدارات خارج مجلد البرنامج، فيمكن الرجوع.
  * **الرجوع يعيد الكود و`.env` والترخيص**؛ وقاعدة البيانات يرجعها المستدعي
    من النسخة التي أُخذت في نفس الترقية (انظر `Admrail-Upgrade.ps1`).

يعمل على شكلين للتثبيت:
  * **شكل المصدر**: `backend/manage.py` موجود (هو ما يُسلَّم فعلًا في الحزمة).
  * **شكل الحزمة المترجمة**: `system/client.json` موجود (بلا سورس).

بلا Django وبلا قاعدة بيانات: نسخ ملفات وفحصها فقط.

الاستخدام:
    python erp_upgrade.py resolve  --source <path>
    python erp_upgrade.py inspect  --install <dir>
    python erp_upgrade.py snapshot --install <dir> --versions <dir> [--keep 3] [--label v5]
    python erp_upgrade.py apply    --install <dir> --source <dir> [--dry-run]
    python erp_upgrade.py restore  --install <dir> --version <dir> [--dry-run]
    python erp_upgrade.py verify   --install <dir> [--env-sha256 <hash>]
    python erp_upgrade.py list     --versions <dir>
    python erp_upgrade.py prune    --versions <dir> --keep 3

كود الخروج: 0 نجاح، 1 فشل. الناتج JSON على stdout والرسالة العربية على stderr.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# ---------------------------------------------------------------- ثوابت الشكل

SOURCE_MARKER = Path("backend") / "manage.py"
CLIENT_MARKER = Path("system") / "client.json"

# ملفات ومجلدات بيانات العميل: لا تُستبدل في التحديث، ولا تُنسخ في اللقطة.
PRESERVED_NAMES = {
    ".env",
    ".env.local",
    "license",
    "logs",
    "backups",
    "media",
    "staticfiles",
    # مجلد المفاتيح (backend/keys أو keys): مفتاح النسخ ومفتاح الحقول.
    # كان غائبًا، والتحديث بـ--delete-stale (وهو ما تنفّذه أداة المالك في
    # Admrail-Upgrade.ps1) يحذف كل ملف ليس في الحزمة الجديدة — فيُمحى
    # المفتاح، ويُولَّد مفتاح حقول جديد صامت (فلا تُفك أرقام الموظفين
    # القومية) وتصير النسخ القديمة غير قابلة للاستعادة. أسرار لا كود.
    "keys",
}
PRESERVED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist-package",
    ".pytest_cache",
    ".mypy_cache",
}
# امتدادات مولَّدة: لا معنى لنسخها في لقطة ولا في تحديث.
SKIP_SUFFIXES = {".pyc", ".pyo", ".log", ".tmp", ".swp"}
# الأداة الشغالة ما تلمسش نفسها: التحديث كان بينسخ tools/owner-toolkit فوق
# نفسه وهو شغال من جواه، فأول ملف مشغول (WinError 32) يوقف التحديث، والأخطر
# إن ملف المساعد erp_upgrade.py نفسه كان ممكن يتشال/يتبدّل فيصير الرجوع
# مستحيلًا. الأداة تُستثنى صراحةً من النسخ والحذف والاسترجاع.
TOOLKIT_PREFIX = ("tools", "owner-toolkit")

VERSION_META = "upgrade.json"
# سجل التحديث الجاري (بند ١٠٢): انقطاع في منتصف نسخ الملفات كان يترك
# كودًا مختلطًا بلا أثر يدل على ما جرى ولا من أين يُرجَع.
JOURNAL_NAME = ".upgrade-journal.json"


class UpgradeError(Exception):
    """خطأ مقروء بالعربية يُعرض للمالك كما هو."""


# ---------------------------------------------------------------- مساعدات


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolved(path: Path) -> Path:
    return path.expanduser().resolve()


def detect_shape(root: Path) -> str:
    """شكل التثبيت: source أو client أو unknown."""
    if (root / SOURCE_MARKER).is_file():
        return "source"
    if (root / CLIENT_MARKER).is_file():
        return "client"
    return "unknown"


def assert_install(root: Path, *, role: str) -> str:
    shape = detect_shape(root)
    if shape == "unknown":
        raise UpgradeError(f"{role}: المجلد ليس تثبيت ERP-v3 صالحًا (لا {SOURCE_MARKER} ولا {CLIENT_MARKER}): {root}")
    return shape


def _zip_member_path(info: zipfile.ZipInfo) -> Path:
    """مسار العضو بعد التحقق منه: لا مسار مطلق ولا `..` يخرج من مجلد الفك."""
    name = info.filename.replace("\\", "/")
    if not name or name.endswith("/"):
        return Path()
    relative = Path(name)
    if relative.is_absolute() or any(part == ".." for part in relative.parts):
        raise UpgradeError(f"الأرشيف يحتوي مسارًا غير آمن ({info.filename}) — أُلغي التحديث.")
    # روابط رمزية في الأرشيف = كتابة خارج المجلد على بعض الأنظمة.
    if (info.external_attr >> 16) & 0o170000 == 0o120000:
        raise UpgradeError(f"الأرشيف يحتوي رابطًا رمزيًا ({info.filename}) — أُلغي التحديث.")
    return relative


def _extract_zip(archive: Path, target: Path) -> None:
    """فك أرشيف الحزمة بأمان: كل عضو يُفحص قبل الكتابة."""
    try:
        with zipfile.ZipFile(archive) as bundle:
            broken = bundle.testzip()
            if broken is not None:
                raise UpgradeError(f"الأرشيف تالف — العضو {broken} لا يُقرأ. لم يُغيَّر شيء.")
            for info in bundle.infolist():
                relative = _zip_member_path(info)
                if not relative.parts:
                    continue
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, open(destination, "wb") as handle:
                    shutil.copyfileobj(source, handle)
    except zipfile.BadZipFile as exc:
        raise UpgradeError(f"الملف ليس أرشيف ZIP صالحًا: {archive} — {exc}") from exc
    except OSError as exc:
        raise UpgradeError(f"تعذّر فك الأرشيف {archive}: {exc}") from exc


def _install_root_inside(root: Path) -> Path | None:
    """مجلد التثبيت داخل شجرة مفكوكة: الجذر نفسه، أو مجلد واحد يغلّفه.

    أرشيف GitHub يضع كل شيء داخل مجلد واحد (`ERP-v3-<sha>`)؛ أرشيف يُصنع من
    داخل المجلد لا يغلّفه. كلاهما مقبول، والغموض (أكثر من مرشّح) يُرفض بدل
    اختيار مجلد عشوائي.
    """
    if detect_shape(root) != "unknown":
        return root
    candidates = [child for child in sorted(root.iterdir()) if child.is_dir() and detect_shape(child) != "unknown"]
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        names = "، ".join(child.name for child in candidates[:5])
        raise UpgradeError(f"الأرشيف يحتوي أكثر من تثبيت ERP-v3 ({names}) — لا يمكن تحديد أيها. فُكّه واختر المجلد.")
    # تعميق واحد إضافي: بعض الأدوات تضيف مجلدًا وسيطًا (مثل `package/`).
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        nested = [item for item in sorted(child.iterdir()) if item.is_dir() and detect_shape(item) != "unknown"]
        if len(nested) == 1:
            return nested[0]
    return None


# ------------------------------------------------- مسار الحزمة كما يُدخله المستخدم

# أقصى ارتفاع في شجرة المجلدات عند البحث عن جذر التثبيت: يكفي لاختيار
# `...\backend` أو `...\backend\media`، ولا يصعد لمجلدات النظام.
MAX_WALK_UP = 4


def clean_user_path(raw: str) -> str:
    r"""مسار الحزمة كما يكتبه أو ينسخه المستخدم — منظّفًا قبل أي فحص.

    «نسخ كمسار» في ويندوز يعطي `"C:\...\ERP-v3-abc"` أحيانًا بعلامات تنصيص،
    وأحيانًا بعلامة `&`، والكتابة اليدوية تترك مسافة أو شرطة أخيرة. رفض هذا
    كله برسالة «المجلد غير موجود» كان يشوّش المالك بلا سبب.
    """
    text = (raw or "").strip()
    # مسافات غير مرئية تلتقط من النسخ (مسافة غير فاصلة، علامات اتجاه، BOM).
    for invisible in ("\u00a0", "\u200f", "\u200e", "\ufeff", "\u202f"):
        text = text.replace(invisible, "")
    text = text.strip()
    # PowerShell «Copy as path» يضع `&` قبل المسار.
    if text.startswith("&"):
        text = text[1:].strip()
    # علامات تنصيص حول المسار كله: إنجليزي وعربي.
    pairs = {
        '"': '"',
        "'": "'",
        "\u201c": "\u201d",
        "\u201e": "\u201d",
        "\u2018": "\u2019",
        "\u00ab": "\u00bb",
        "\u2039": "\u203a",
    }
    while len(text) >= 2 and text[0] in pairs and text[-1] == pairs[text[0]]:
        text = text[1:-1].strip()
    # بادئة المسار الطويل في ويندوز.
    for prefix in ("\\\\?\\", "\\\\.\\"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
    text = os.path.expandvars(text)
    text = os.path.expanduser(text)
    # شرطة أخيرة زائدة (لا نلمس جذر قرص مثل `C:\`).
    if text and text[-1] in "\\/":
        candidate = text.rstrip("\\/")
        if not (len(candidate) == 2 and candidate[1] == ":"):
            text = candidate
    return text


def _locate_folder_root(root: Path) -> Path | None:
    """جذر التثبيت من مجلد اختاره المستخدم — ولو اختار مجلدًا داخله أو يغلّفه.

    المالك وقف عند الخطوة دي فعلًا: اختار `...\backend` فطلع له «المجلد غير
    موجود». الاختيار الصح واحد، والتطبيق يقدر يوصله بنفسه من أي مستوى:
      * جذر التثبيت نفسه (backend\\manage.py جوّه) — كما هو.
      * مجلد جوّه التثبيت (backend، frontend، tools، media ...) — نصعد.
      * مجلد بيغلّف التثبيت (ERP-v3-<sha> أو package/) — ننزل.
    """
    if detect_shape(root) != "unknown":
        return root
    # (١) اختار مجلدًا جوّه تثبيت قائم
    for ancestor in list(root.parents)[:MAX_WALK_UP]:
        if detect_shape(ancestor) != "unknown":
            return ancestor
    # (٢) اختار مجلدًا بيغلّف التثبيت
    inside = _install_root_inside(root)
    if inside is not None:
        return inside
    return None


def _folder_hint(root: Path) -> str:
    """أول أسماء المجلد اللي اختاره المستخدم — تدلّه على اختياره الغلط."""
    try:
        names = [child.name for child in sorted(root.iterdir())[:6]]
    except OSError:
        return ""
    return "، ".join(names)


def _folder_error(root: Path) -> UpgradeError:
    hint = _folder_hint(root)
    lines = [f"المجلد اللي اخترته مش حزمة ERP-v3: مفيش فيه {SOURCE_MARKER} ولا {CLIENT_MARKER}."]
    if hint:
        lines.append(f"اللي جواه: {hint}")
    lines.append("اختار المجلد اللي جوّاه backend و frontend و tools مع بعض — مش مجلد backend نفسه.")
    return UpgradeError("\n".join(lines))


def _zip_install_roots(names: list[str]) -> list[tuple[str, str]]:
    """جذر التثبيت داخل أرشيف بلا فكّه: من أسماء الأعضاء فقط.

    ترجع [(الجذر النسبي, الشكل)]. الجذر `""` معناه أن التثبيت في جذر الأرشيف
    نفسه (أرشيف صُنع من داخل المجلد).
    """
    found: dict[str, str] = {}
    for name in names:
        normalized = name.replace("\\", "/").lstrip("/")
        for marker, shape in ((SOURCE_MARKER.as_posix(), "source"), (CLIENT_MARKER.as_posix(), "client")):
            if normalized == marker:
                found.setdefault("", shape)
            elif normalized.endswith("/" + marker):
                found.setdefault(normalized[: -len(marker) - 1].strip("/"), shape)
    return sorted(found.items())


def resolve_source(raw: str) -> dict:
    """تفسير مسار الحزمة كما أدخله المستخدم وإرجاع جذر التثبيت الصحيح.

    يقبل: ملف ZIP، مجلد الحزمة، مجلدًا جوّاه (`backend`)، أو المجلد الذي
    يغلّف الحزمة. كل رفض هنا رسالة عربية تقول ما الذي اختاره وما يختار
    بدلًا منه — لا «المجلد غير موجود» بلا سبب.
    """
    text = clean_user_path(raw)
    if not text:
        raise UpgradeError("مسار الحزمة فاضي — اختار ملف ZIP أو مجلد الحزمة.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        path = Path(os.path.normpath(str(path)))
    except (OSError, ValueError) as exc:
        raise UpgradeError(f"تعذّر قراءة المسار: {text} — {exc}") from exc

    if not path.exists():
        raise UpgradeError(
            f"المسار غير موجود: {text}\n"
            "اتأكد إن الحزمة مفكوكة على الجهاز فعلًا — الـZIP لازم يُفكّ قبل اختيار مجلده، "
            "وإن المسار متلصق كامل. لو نسخته من ويندوز، شيل علامات التنصيص من أوله وآخره."
        )

    if path.is_dir():
        root = _locate_folder_root(path)
        if root is None:
            raise _folder_error(path)
        note = ""
        if root != path:
            note = f"المجلد اللي اخترته مش جذر البرنامج — اتقرأ الجذر الصح: {root}"
        return {
            "input": raw,
            "path": str(path),
            "kind": "folder",
            "root": str(root),
            "shape": detect_shape(root),
            "note": note,
        }

    # ملف: إمّا ZIP، وإمّا ملف داخل الحزمة اختاره المستخدم بالغلط.
    if path.name.lower() in {"manage.py", "client.json"}:
        root = _locate_folder_root(path.parent)
        if root is not None:
            return {
                "input": raw,
                "path": str(path),
                "kind": "folder",
                "root": str(root),
                "shape": detect_shape(root),
                "note": f"اخترت ملف {path.name} — اتقرأ جذر البرنامج اللي فوقه: {root}",
            }
    if path.suffix.lower() != ".zip":
        raise UpgradeError(
            f"الملف اللي اخترته مش ZIP: {path.name}\n"
            "الحزمة بتكون ملف .zip أو مجلد مفكوك فيه backend و frontend و tools."
        )
    try:
        with zipfile.ZipFile(path) as bundle:
            names = bundle.namelist()
    except zipfile.BadZipFile as exc:
        raise UpgradeError(f"الملف مش أرشيف ZIP سليم: {path} — {exc}") from exc
    except OSError as exc:
        raise UpgradeError(f"تعذّر قراءة الأرشيف {path}: {exc}") from exc

    roots = _zip_install_roots(names)
    if not roots:
        raise UpgradeError(
            "الأرشيف لا يحتوي تثبيت ERP-v3 (لا backend/manage.py ولا system/client.json) — تأكد أنه أرشيف البرنامج لا أرشيف آخر."
        )
    if len(roots) > 1:
        listed = "، ".join((item[0] or ".") for item in roots[:5])
        raise UpgradeError(f"الأرشيف يحتوي أكثر من تثبيت ERP-v3 ({listed}) — لا يمكن تحديد أيها. فُكّه واختر المجلد.")
    inner, shape = roots[0]
    note = ""
    if inner:
        note = f"جذر البرنامج جوّه الأرشيف: {inner} — يتفكّ في مجلد مؤقت ويُحدَّث منه."
    return {
        "input": raw,
        "path": str(path),
        "kind": "zip",
        "root": inner,
        "shape": shape,
        "note": note,
    }


def prepare_source(source: Path) -> tuple[Path, Path | None]:
    """مجلد الحزمة الجديدة — من مجلد كما هو أو من ملف ZIP.

    ترجع (مجلد المصدر, مجلد مؤقت يجب حذفه بعد الانتهاء أو None).
    كل رفض يقع هنا **قبل** أي تغيير في التثبيت: أرشيف تالف أو غريب لا
    يلمس شيئًا، فلا يحتاج rollback أصلًا.
    """
    if source.is_dir():
        # الاختيار الصح للجذر واحد، لكن المستخدم قد يختار `backend` أو المجلد
        # اللي يغلّف الحزمة — نوصله بنفسه بدل ما نرفض بـ«المجلد غير موجود».
        root = _locate_folder_root(source)
        if root is None:
            raise _folder_error(source)
        return root, None
    if not source.exists():
        raise UpgradeError(f"الحزمة الجديدة غير موجودة: {source}")
    if source.suffix.lower() != ".zip":
        raise UpgradeError(f"المصدر ملف وليس مجلدًا ولا أرشيف ZIP: {source}")
    temp = Path(tempfile.mkdtemp(prefix="erp-update-"))
    try:
        _extract_zip(source, temp)
        root = _install_root_inside(temp)
        if root is None:
            raise UpgradeError(
                "الأرشيف لا يحتوي تثبيت ERP-v3 (لا backend/manage.py ولا system/client.json) — تأكد أنه أرشيف البرنامج لا أرشيف آخر."
            )
        return root, temp
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def _preserved(relative: Path) -> bool:
    """هل هذا المسار بيانات عميل (لا يُستبدل ولا يُنسخ)؟"""
    parts = relative.parts
    if not parts:
        return False
    if tuple(parts[:2]) == TOOLKIT_PREFIX:
        return True
    if any(part in PRESERVED_DIRS for part in parts[:-1]):
        return True
    # أي مجلد بيانات عميل في المسار: backend/media، backend/backups، system/license ...
    if any(part in PRESERVED_NAMES for part in parts[:-1]):
        return True
    if parts[-1] in PRESERVED_NAMES:
        return True
    return relative.suffix.lower() in SKIP_SUFFIXES


def iter_files(root: Path, *, include_preserved: bool):
    """كل ملفات الشجرة (بلا مجلدات بيانات العميل إلا إن طُلب)."""
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if not include_preserved and _preserved(relative):
            continue
        yield relative


def _copy_file(source: Path, target: Path) -> None:
    """نسخ ذري لكل ملف: مؤقت في مجلد الوجهة ثم استبدال.

    النسخ المباشر فوق الهدف كان يترك ملفًا مقطوعًا لو انقطعت الكهرباء
    في منتصفه — كود مختلط بملفات نصف مكتوبة لا تُكتشف إلا عند الإقلاع.
    هنا كل ملف إما قديم كامل أو جديد كامل.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.upgrade-tmp-{os.getpid()}")
    try:
        shutil.copy2(source, temp)
        os.replace(temp, target)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def env_path(root: Path) -> Path:
    """مسار `.env` الفعلي لهذا الشكل.

    وضع المصدر: `.env` في جذر التثبيت. وضع الحزمة المترجمة: `system/.env`
    (المشغّل يضبط `ENV_FILE` هناك). البحث في المكانين يمنع فشل التحقق
    ولقطة إصدار بلا أسرار عند أي عميل حقيقي.
    """
    direct = root / ".env"
    if direct.is_file():
        return direct
    if detect_shape(root) == "client":
        nested = root / "system" / ".env"
        if nested.is_file():
            return nested
    return direct


def env_sha256(root: Path) -> str:
    env = env_path(root)
    if not env.is_file():
        return ""
    return _sha256(env)


def _guard_paths(install: Path, other: Path, *, other_role: str) -> None:
    if install == other:
        raise UpgradeError("المساران متطابقان — لا معنى للتحديث من مجلد إلى نفسه.")
    if install in other.parents or other in install.parents:
        raise UpgradeError(f"{other_role} داخل مجلد البرنامج أو العكس — اختر مجلدًا مستقلًا خارج التثبيت: {other}")


def _guard_versions(install: Path, versions: Path) -> None:
    if versions == install or install in versions.parents:
        raise UpgradeError(
            f"مجلد الإصدارات داخل مجلد البرنامج — لقطات الإصدارات تُكتب خارجه حتى لا تُمسح معه: {versions}"
        )


# ---------------------------------------------------------------- العمليات


def inspect(install: Path) -> dict:
    shape = assert_install(install, role="التثبيت")
    return {
        "install": str(install),
        "shape": shape,
        "version": _read_version(install),
        "env": bool(env_path(install).is_file()),
        "env_path": str(env_path(install)),
        "env_sha256": env_sha256(install),
        "license": _license_files(install),
        "files": sum(1 for _ in iter_files(install, include_preserved=False)),
        "media_dir": str(_media_dir(install)),
        "backup_dir_in_install": str(_in_install_backup_dir(install)),
    }


def _read_version(root: Path) -> str:
    for candidate in (root / "VERSION.txt", root / "system" / "VERSION.txt"):
        if candidate.is_file():
            try:
                first = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in first[:4]:
                if line.strip():
                    return line.strip()
    return ""


def _license_files(root: Path) -> list[str]:
    for candidate in (root / "license", root / "system" / "license"):
        if candidate.is_dir():
            return sorted(p.name for p in candidate.iterdir() if p.is_file())
    return []


def _media_dir(root: Path) -> Path:
    """مجلد المرفقات الفعلي في هذا الشكل."""
    if detect_shape(root) == "client":
        return root / "system" / "data" / "media"
    return root / "backend" / "media"


def _in_install_backup_dir(root: Path) -> Path:
    """مجلد النسخ الافتراضي حين لا يضبط BACKUP_DIR خارجه."""
    if detect_shape(root) == "client":
        return root / "system" / "data" / "backups"
    return root / "backend" / "backups"


def journal_path(install: Path) -> Path:
    """مسار سجل التحديث — داخل مجلد النسخ المحفوظ فلا يُنسخ ولا يُحذف كملف كود."""
    return _in_install_backup_dir(install) / JOURNAL_NAME


def read_journal(install: Path) -> dict | None:
    path = journal_path(install)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "corrupt", "path": str(path)}
    if isinstance(payload, dict):
        payload.setdefault("state", "unknown")
        payload["path"] = str(path)
        return payload
    return {"state": "corrupt", "path": str(path)}


def _write_journal(install: Path, payload: dict) -> Path:
    """كتابة ذرّية: ملف مؤقت ثم استبدال، فلا يبقى سجل نصف مكتوب."""
    path = journal_path(install)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {**payload, "install": str(install), "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    temp = path.with_suffix(path.suffix + ".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    return path


def _interrupted(install: Path) -> dict | None:
    """سجل تحديث لم يُكمل — التثبيت في حالة غير معروفة."""
    journal = read_journal(install)
    if journal is None:
        return None
    if journal.get("state") in {"done", "recovered"}:
        return None
    return journal


def recover(install: Path, version: Path | None = None, *, dry_run: bool = False) -> dict:
    """إرجاع تثبيت انقطع تحديثه من لقطة الإصدار المسجَّلة في السجل."""
    assert_install(install, role="التثبيت")
    journal = read_journal(install)
    if journal is None:
        raise UpgradeError("لا يوجد سجل تحديث في هذا التثبيت — لا شيء يُرجَع.")
    if journal.get("state") in {"done", "recovered"}:
        return {"install": str(install), "state": journal["state"], "nothing_to_do": True}
    target = version or (Path(journal["snapshot"]) if journal.get("snapshot") else None)
    if target is None:
        raise UpgradeError("التحديث انقطع قبل تسجيل لقطة الإصدار — حدّد اللقطة صراحةً: recover --version <مجلد اللقطة>.")
    if not target.is_dir():
        raise UpgradeError(f"لقطة الإرجاع غير موجودة: {target}")
    report = restore(install, target, dry_run=dry_run, delete_extras=True)
    if not dry_run:
        _write_journal(
            install,
            {
                "state": "recovered",
                "snapshot": str(target),
                "started_at": journal.get("started_at"),
                "source": journal.get("source"),
                "recovered_from": str(target),
            },
        )
    report["state"] = "recovered"
    report["journal"] = str(journal_path(install))
    return report


def snapshot(install: Path, versions: Path, *, keep: int = 3, label: str = "", protect: tuple[str, ...] = ()) -> dict:
    """لقطة للإصدار الحالي (كود + .env + ترخيص) خارج مجلد البرنامج."""
    shape = assert_install(install, role="التثبيت")
    _guard_versions(install, versions)
    if keep < 1:
        raise UpgradeError("عدد الإصدارات المحفوظة لازم يكون 1 على الأقل.")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = versions / stamp
    suffix = 2
    while target.exists():
        target = versions / f"{stamp}-{suffix}"
        suffix += 1
    # اللقطة تُبنى في مجلد ".partial" وتتنقل باسمها النهائي بعد نجاحها فقط.
    # السبب (٢ يناير): لقطة انقطعت في النص بسبب ملف مشغول فضل مجلدها موجودًا
    # بلا محتوى كامل، فالرجوع قال «لقطة الإصدار غير صالحة» بعد ما التحديث فشل —
    # أي إن اللقطة الوحيدة المتاحة كانت ناقصة بالظبط وقت الحاجة لها.
    partial = target.with_name(target.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial, ignore_errors=True)
    try:
        copied = 0
        for relative in iter_files(install, include_preserved=False):
            _copy_file(install / relative, partial / "install" / relative)
            copied += 1
        # بيانات الهوية والإعداد الصغيرة: تُنسخ صريحًا (لا المرفقات ولا النسخ).
        # المكان من الشكل نفسه: `.env` في الجذر للمصدر، و`system/.env` للحزمة.
        env_file = env_path(install)
        secret_files: list[str] = []
        for secret in (env_file, env_file.parent / ".env.local"):
            if secret.is_file():
                dest = partial / "install" / secret.relative_to(install)
                _copy_file(secret, dest)
                copied += 1
                secret_files.append(str(secret.relative_to(install)))
                # أسرار صريحة في اللقطة حتى يشفّرها المستدعي: صلاحيات ضيقة
                # فورًا، وذكرها في البيان حتى لا تُنسى (.env.local كان يُنسخ
                # صريحًا بلا أي أثر يدل عليه).
                try:
                    os.chmod(dest, 0o600)
                except OSError:
                    pass
        license_dir = install / ("system/license" if shape == "client" else "license")
        if license_dir.is_dir():
            for path in sorted(license_dir.iterdir()):
                if path.is_file():
                    _copy_file(path, partial / "install" / license_dir.relative_to(install) / path.name)
                    copied += 1
        meta = {
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "shape": shape,
            "label": label,
            "version": _read_version(install),
            "install": str(install),
            "files": copied,
            "secret_files": secret_files,
            "env_sha256": env_sha256(install),
            "license": _license_files(install),
        }
    except BaseException:
        # لقطة فاشلة تُمسح فورًا: مجلد ".partial" ما يفضلش أثر يدّعي
        # وجود لقطة صالحة (وده اللي خلّى الرجوع يقول «لقطة غير صالحة»).
        shutil.rmtree(partial, ignore_errors=True)
        raise
    # الحارس الأخير: لقطة بلا مجلد install أو بلا علامة الشكل = ناقصة، تُرفض
    # هنا بدل ما تُعتمد وتفشل وقت الرجوع.
    marker = partial / "install" / SOURCE_MARKER if shape == "source" else partial / "install" / CLIENT_MARKER
    if not marker.is_file():
        shutil.rmtree(partial, ignore_errors=True)
        raise UpgradeError(
            "لم تكتمل لقطة الإصدار (ناقص ملفات الكود) — لم تُعتمد. "
            "أغلق البرنامج والملفات المفتوحة وأعد المحاولة."
        )
    partial.mkdir(parents=True, exist_ok=True)
    (partial / VERSION_META).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(partial, target)
    # اللقطة الجديدة محمية، وكذلك أي إصدار جارٍ الرجوع إليه: التدوير لا يمسح
    # اللقطة التي نرجّع بها في منتصف عملية الرجوع.
    pruned = prune(versions, keep=keep, protect=(target.name, *protect))
    return {"snapshot": str(target), "files": copied, "meta": meta, "pruned": pruned}


def apply_update(
    install: Path,
    source: Path,
    *,
    dry_run: bool = False,
    delete_stale: bool = False,
    snapshot_path: Path | None = None,
    force: bool = False,
) -> dict:
    """نسخ كود الإصدار الجديد فوق التثبيت — من مجلد أو من أرشيف ZIP.

    الأرشيف يُفكّ في مجلد مؤقت خارج التثبيت ويُحذف بعده دائمًا، فلا يبقى
    أثر لفكّ الأرشيف ولا تُنسخ ملفات مؤقتة إلى تثبيت العميل.
    """
    resolved, temp = prepare_source(source)
    try:
        payload = _apply_update(
            install,
            resolved,
            dry_run=dry_run,
            delete_stale=delete_stale,
            snapshot_path=snapshot_path,
            force=force,
        )
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)
    if temp is not None:
        payload["source_archive"] = str(source)
    return payload


def _apply_update(
    install: Path,
    source: Path,
    *,
    dry_run: bool = False,
    delete_stale: bool = False,
    snapshot_path: Path | None = None,
    force: bool = False,
) -> dict:
    """نسخ كود الإصدار الجديد فوق التثبيت، مع الحفاظ على بيانات العميل.

    التحديث يسجّل نفسه في `JOURNAL_NAME` قبل أول ملف: انقطاع في المنتصف
    (كهرباء، إغلاق، فشل) يترك أثرًا يُكتشف في المحاولة التالية ويُرجَع منه
    بدل أن يُكمل فوق كود مختلط.
    """
    install_shape = assert_install(install, role="التثبيت")
    source_shape = assert_install(source, role="الحزمة الجديدة")
    if install_shape != source_shape:
        raise UpgradeError(
            f"الشكلان مختلفان — التثبيت {install_shape} والحزمة {source_shape}. "
            "لا يُنقل تثبيت مصدر إلى حزمة مترجمة أو العكس."
        )
    _guard_paths(install, source, other_role="الحزمة الجديدة")
    pending = _interrupted(install)
    if pending is not None and force and not dry_run:
        # إعادة تحديث كاملة بعد فشل نصّي: النسخ ذري لكل ملف، وإعادة النسخ من
        # الحزمة الصحيحة تعيد التثبيت لحالة متسقة. تُسجَّل المحاولة السابقة
        # في السجل ثم يُفتح سجل جديد — لا نكمل فوق كود مختلط بلا أثر.
        _write_journal(
            install,
            {
                "state": "superseded",
                "started_at": pending.get("started_at", ""),
                "source": pending.get("source", ""),
                "snapshot": pending.get("snapshot", ""),
                "superseded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
        )
        pending = None
    if pending is not None and not dry_run:
        raise UpgradeError(
            "تحديث سابق انقطع في منتصف نسخ الملفات، والتثبيت الآن بكود مختلط. "
            f'ارجع أولًا من اللقطة: erp_upgrade.py recover --install "{install}"'
            + (f' --version "{pending.get("snapshot")}"' if pending.get("snapshot") else "")
            + f" (بداية المحاولة المنقطعة: {pending.get('started_at') or 'غير مسجّلة'})."
        )
    before = env_sha256(install)
    copied = 0
    unchanged = 0
    planned: list[str] = []
    if not dry_run:
        _write_journal(
            install,
            {
                "state": "in-progress",
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "source": str(source),
                "snapshot": str(snapshot_path) if snapshot_path else "",
                "delete_stale": bool(delete_stale),
                "env_sha256_before": before,
            },
        )
    locked: list[str] = []
    for relative in iter_files(source, include_preserved=False):
        target = install / relative
        origin = source / relative
        planned.append(str(relative))
        if (
            not force
            and target.is_file()
            and target.stat().st_size == origin.stat().st_size
            and _sha256(target) == _sha256(origin)
        ):
            unchanged += 1
            continue
        if not dry_run:
            try:
                _copy_file(source / relative, target)
            except OSError as exc:
                # ملف مشغول: مسارات الأداة تُتخطى بتحذير (الأداة شغالة من جواها)،
                # وأي ملف تاني يوقف التحديث برسالة تقول الملف والسبب — لا نصف
                # تحديث صامت.
                if tuple(Path(relative).parts[:2]) == TOOLKIT_PREFIX:
                    locked.append(str(relative))
                    continue
                raise UpgradeError(
                    f"الملف {relative} مشغول بعملية أخرى ({exc}). "
                    "أوقف البرنامج من تبويب «الحالة والتشغيل» وأعد المحاولة."
                ) from exc
        copied += 1
    stale = sorted(
        str(relative) for relative in iter_files(install, include_preserved=False) if not (source / relative).is_file()
    )
    deleted: list[str] = []
    if delete_stale and not dry_run:
        # حذف آمن: القائمة أعلاه لا تحتوي إلا ملفات الكود (بيانات العميل مستثناة
        # في iter_files)، وكل حذف يُسجَّل. كود قديم باقٍ = كود مختلط.
        for relative in stale:
            if _preserved(Path(relative)):
                continue
            try:
                (install / relative).unlink()
                deleted.append(relative)
            except OSError:
                continue
    after = env_sha256(install)
    if not dry_run and before and after != before:
        _write_journal(
            install,
            {
                "state": "failed",
                "started_at": read_journal(install).get("started_at") if read_journal(install) else "",
                "source": str(source),
                "snapshot": str(snapshot_path) if snapshot_path else "",
                "error": "تغيّر .env أثناء التحديث",
            },
        )
        raise UpgradeError("تغيّر .env أثناء التحديث — أوقف العمل وارجع للقطة الإصدار فورًا.")
    if not dry_run:
        journal = read_journal(install) or {}
        _write_journal(
            install,
            {
                "state": "done",
                "started_at": journal.get("started_at", ""),
                "source": str(source),
                "snapshot": str(snapshot_path) if snapshot_path else "",
                "copied": copied,
                "deleted": len(deleted),
            },
        )
    return {
        "install": str(install),
        "source": str(source),
        "shape": install_shape,
        "copied": copied,
        "unchanged": unchanged,
        "stale_in_install": stale[:50],
        "stale_count": len(stale),
        "deleted": deleted[:200],
        "deleted_count": len(deleted),
        "env_sha256": after,
        "dry_run": dry_run,
        "planned_files": len(planned),
        # مسارات الأداة اللي اتخطّت لأنها مشغولة (لو حصل): التحديث بيكمل
        # والأداة تتحدّث لاحقًا يدويًا من الحزمة.
        "locked_skipped": locked,
        "toolkit_untouched": True,
    }


def restore(install: Path, version: Path, *, dry_run: bool = False, delete_extras: bool = False) -> dict:
    """إرجاع الكود و.env والترخيص من لقطة إصدار.

    `delete_extras`: حذف ملفات كود موجودة في التثبيت وليست في اللقطة.
    إرجاع بلا حذف يترك ملفات الإصدار الأحدث مكانها = كود مختلط، وهو
    بالضبط ما يُفترض أن يمنعه الرجوع (بند ١٠٤/١٠٢). بيانات العميل
    (`_preserved`) لا تُمس.
    """
    assert_install(install, role="التثبيت")
    tree = version / "install"
    if not tree.is_dir():
        raise UpgradeError(
            f"لقطة الإصدار ناقصة (لا مجلد install): {version} — "
            "غالبًا انقطعت أثناء إنشائها. استخدم نسخة قاعدة البيانات من مجلد النسخ الاحتياطي بدلًا منها."
        )
    if not ((tree / SOURCE_MARKER).is_file() or (tree / CLIENT_MARKER).is_file()):
        raise UpgradeError(
            f"لقطة الإصدار ناقصة (ملفات الكود غير مكتملة): {version} — "
            "لا تصلح للرجوع؛ استخدم نسخة قاعدة البيانات من مجلد النسخ الاحتياطي."
        )
    meta = {}
    meta_path = version / VERSION_META
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    restored = 0
    for relative in iter_files(tree, include_preserved=True):
        if not dry_run:
            _copy_file(tree / relative, install / relative)
        restored += 1
    removed: list[str] = []
    if delete_extras:
        for relative in iter_files(install, include_preserved=False):
            if (tree / relative).is_file():
                continue
            if _preserved(relative):
                continue
            removed.append(str(relative))
            if not dry_run:
                try:
                    (install / relative).unlink()
                except OSError:
                    continue
    return {
        "install": str(install),
        "version": str(version),
        "restored": restored,
        "removed": removed[:200],
        "removed_count": len(removed),
        "meta": meta,
        "dry_run": dry_run,
    }


def verify(install: Path, *, expected_env: str = "") -> dict:
    """فحص ما بعد التحديث: الكود موجود، وبيانات العميل كما هي.

    الترخيص تحذير لا خطأ: مجلد الترخيص لا يُلمس أثناء التحديث، والتشغيل
    يفرض الترخيص أو يعمل بدونه حسب `LICENSE_ENFORCEMENT`. إيقاف التحديث
    بعد نسخ الكود بسبب ترخيص غائب يترك التثبيت نصف محدَّث بلا سبب.
    """
    shape = assert_install(install, role="التثبيت")
    problems: list[str] = []
    warnings: list[str] = []
    env = env_sha256(install)
    if not env:
        problems.append("لا يوجد ملف .env — التثبيت لن يعمل.")
    elif expected_env and env != expected_env:
        problems.append("بصمة .env تغيّرت عن قيمة ما قبل التحديث.")
    license_files = _license_files(install)
    if not license_files:
        warnings.append("لا يوجد ملف ترخيص في مجلد license — التحديث لم يمسّه؛ تأكد من وضع التشغيل.")
    if shape == "source":
        if not (install / SOURCE_MARKER).is_file():
            problems.append("backend/manage.py غير موجود بعد التحديث.")
        if not (install / "requirements.txt").is_file():
            problems.append("requirements.txt غير موجود بعد التحديث.")
    else:
        config = install / CLIENT_MARKER
        try:
            exe = json.loads(config.read_text(encoding="utf-8")).get("exe", "erp-backend.exe")
        except (OSError, ValueError):
            exe = "erp-backend.exe"
        if not (install / "system" / exe).is_file():
            problems.append(f"الملف التنفيذي غير موجود بعد التحديث: system/{exe}")
    return {
        "install": str(install),
        "shape": shape,
        "ok": not problems,
        "problems": problems,
        "warnings": warnings,
        "license": license_files,
        "env_sha256": env,
        "version": _read_version(install),
    }


def list_versions(versions: Path) -> dict:
    items = []
    if versions.is_dir():
        for path in sorted(versions.iterdir()):
            if not path.is_dir():
                continue
            meta = {}
            meta_path = path / VERSION_META
            if meta_path.is_file():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    meta = {}
            items.append({"path": str(path), "name": path.name, "meta": meta})
    items.sort(key=lambda item: item["name"], reverse=True)
    return {"versions": items, "count": len(items)}


def prune(versions: Path, *, keep: int = 3, protect: str | tuple[str, ...] = ()) -> list[str]:
    """حذف الإصدارات الأقدم والاحتفاظ بأحدث keep."""
    if keep < 1:
        raise UpgradeError("عدد الإصدارات المحفوظة لازم يكون 1 على الأقل.")
    entries = (
        sorted(
            (path for path in versions.iterdir() if path.is_dir() and (path / VERSION_META).is_file()),
            key=lambda path: path.name,
            reverse=True,
        )
        if versions.is_dir()
        else []
    )
    protected = {protect} if isinstance(protect, str) else set(protect)
    removed = []
    for path in entries[keep:]:
        if path.name in protected:
            continue
        shutil.rmtree(path, ignore_errors=True)
        removed.append(path.name)
    return removed


# ---------------------------------------------------------------- واجهة CLI


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="تحديث تثبيت ERP-v3 والرجوع لإصدار سابق.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("resolve")
    p.add_argument("--source", required=True, help="مسار الحزمة كما كتبه المستخدم: ZIP أو مجلد.")

    p = sub.add_parser("inspect")
    p.add_argument("--install", required=True)

    p = sub.add_parser("snapshot")
    p.add_argument("--install", required=True)
    p.add_argument("--versions", required=True)
    p.add_argument("--keep", type=int, default=3)
    p.add_argument("--label", default="")
    p.add_argument("--protect", action="append", default=[], help="اسم لقطة لا تُحذف في التدوير (قابلة للتكرار).")

    p = sub.add_parser("apply")
    p.add_argument("--force", action="store_true", help="إعادة تحديث كاملة حتى لو فيه محاولة منقطعة")
    p.add_argument("--install", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--delete-stale",
        action="store_true",
        help="حذف ملفات الكود التي لم تعد في الإصدار الجديد (بيانات العميل لا تُمس).",
    )
    p.add_argument("--snapshot", default="", help="مجلد لقطة الإصدار (يُسجَّل في سجل التحديث للإرجاع).")

    p = sub.add_parser("recover")
    p.add_argument("--install", required=True)
    p.add_argument("--version", default="", help="مجلد اللقطة (افتراضيًا المسجَّل في السجل).")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("restore")
    p.add_argument("--install", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--delete-extras",
        action="store_true",
        help="حذف ملفات الكود التي ليست في اللقطة (رجوع بلا كود مختلط).",
    )

    p = sub.add_parser("verify")
    p.add_argument("--install", required=True)
    p.add_argument("--env-sha256", default="")

    p = sub.add_parser("list")
    p.add_argument("--versions", required=True)

    p = sub.add_parser("prune")
    p.add_argument("--versions", required=True)
    p.add_argument("--keep", type=int, default=3)

    args = parser.parse_args(argv)

    try:
        if args.command == "resolve":
            payload = resolve_source(args.source)
        elif args.command == "inspect":
            payload = inspect(_resolved(Path(args.install)))
        elif args.command == "snapshot":
            payload = snapshot(
                _resolved(Path(args.install)),
                _resolved(Path(args.versions)),
                keep=args.keep,
                label=args.label,
                protect=tuple(args.protect or ()),
            )
        elif args.command == "apply":
            payload = apply_update(
                _resolved(Path(args.install)),
                _resolved(Path(args.source)),
                dry_run=args.dry_run,
                delete_stale=args.delete_stale,
                snapshot_path=_resolved(Path(args.snapshot)) if args.snapshot else None,
                force=getattr(args, "force", False),
            )
        elif args.command == "recover":
            payload = recover(
                _resolved(Path(args.install)),
                _resolved(Path(args.version)) if args.version else None,
                dry_run=args.dry_run,
            )
        elif args.command == "restore":
            payload = restore(
                _resolved(Path(args.install)),
                _resolved(Path(args.version)),
                dry_run=args.dry_run,
                delete_extras=args.delete_extras,
            )
        elif args.command == "verify":
            payload = verify(_resolved(Path(args.install)), expected_env=args.env_sha256)
        elif args.command == "list":
            payload = list_versions(_resolved(Path(args.versions)))
        else:  # prune
            removed = prune(_resolved(Path(args.versions)), keep=args.keep)
            payload = {"removed": removed}
    except UpgradeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"خطأ في الملفات: {exc}", file=sys.stderr)
        return 1

    _emit(payload)
    if args.command == "verify" and not payload.get("ok", True):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
