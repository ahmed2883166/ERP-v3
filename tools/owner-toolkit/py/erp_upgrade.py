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
import shutil
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------- ثوابت الشكل

SOURCE_MARKER = Path("backend") / "manage.py"
CLIENT_MARKER = Path("system") / "client.json"

# ملفات ومجلدات بيانات العميل: لا تُستبدل في التحديث، ولا تُنسخ في اللقطة.
PRESERVED_NAMES = {".env", ".env.local", "license", "logs", "backups", "media", "staticfiles"}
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

VERSION_META = "upgrade.json"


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


def _preserved(relative: Path) -> bool:
    """هل هذا المسار بيانات عميل (لا يُستبدل ولا يُنسخ)؟"""
    parts = relative.parts
    if not parts:
        return False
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
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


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
    copied = 0
    for relative in iter_files(install, include_preserved=False):
        _copy_file(install / relative, target / "install" / relative)
        copied += 1
    # بيانات الهوية والإعداد الصغيرة: تُنسخ صريحًا (لا المرفقات ولا النسخ).
    # المكان من الشكل نفسه: `.env` في الجذر للمصدر، و`system/.env` للحزمة.
    env_file = env_path(install)
    if env_file.is_file():
        _copy_file(env_file, target / "install" / env_file.relative_to(install))
        copied += 1
    local_env = env_file.parent / ".env.local"
    if local_env.is_file():
        _copy_file(local_env, target / "install" / local_env.relative_to(install))
        copied += 1
    license_dir = install / ("system/license" if shape == "client" else "license")
    if license_dir.is_dir():
        for path in sorted(license_dir.iterdir()):
            if path.is_file():
                _copy_file(path, target / "install" / license_dir.relative_to(install) / path.name)
                copied += 1
    meta = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "shape": shape,
        "label": label,
        "version": _read_version(install),
        "install": str(install),
        "files": copied,
        "env_sha256": env_sha256(install),
        "license": _license_files(install),
    }
    target.mkdir(parents=True, exist_ok=True)
    (target / VERSION_META).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    # اللقطة الجديدة محمية، وكذلك أي إصدار جارٍ الرجوع إليه: التدوير لا يمسح
    # اللقطة التي نرجّع بها في منتصف عملية الرجوع.
    pruned = prune(versions, keep=keep, protect=(target.name, *protect))
    return {"snapshot": str(target), "files": copied, "meta": meta, "pruned": pruned}


def apply_update(install: Path, source: Path, *, dry_run: bool = False, delete_stale: bool = False) -> dict:
    """نسخ كود الإصدار الجديد فوق التثبيت، مع الحفاظ على بيانات العميل."""
    install_shape = assert_install(install, role="التثبيت")
    source_shape = assert_install(source, role="الحزمة الجديدة")
    if install_shape != source_shape:
        raise UpgradeError(
            f"الشكلان مختلفان — التثبيت {install_shape} والحزمة {source_shape}. "
            "لا يُنقل تثبيت مصدر إلى حزمة مترجمة أو العكس."
        )
    _guard_paths(install, source, other_role="الحزمة الجديدة")
    before = env_sha256(install)
    copied = 0
    unchanged = 0
    planned: list[str] = []
    for relative in iter_files(source, include_preserved=False):
        target = install / relative
        origin = source / relative
        planned.append(str(relative))
        if target.is_file() and target.stat().st_size == origin.stat().st_size and _sha256(target) == _sha256(origin):
            unchanged += 1
            continue
        if not dry_run:
            _copy_file(source / relative, target)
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
        raise UpgradeError("تغيّر .env أثناء التحديث — أوقف العمل وارجع للقطة الإصدار فورًا.")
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
    }


def restore(install: Path, version: Path, *, dry_run: bool = False) -> dict:
    """إرجاع الكود و.env والترخيص من لقطة إصدار."""
    assert_install(install, role="التثبيت")
    tree = version / "install"
    if not tree.is_dir():
        raise UpgradeError(f"لقطة الإصدار غير صالحة (لا مجلد install): {version}")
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
    return {
        "install": str(install),
        "version": str(version),
        "restored": restored,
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

    p = sub.add_parser("inspect")
    p.add_argument("--install", required=True)

    p = sub.add_parser("snapshot")
    p.add_argument("--install", required=True)
    p.add_argument("--versions", required=True)
    p.add_argument("--keep", type=int, default=3)
    p.add_argument("--label", default="")
    p.add_argument("--protect", action="append", default=[], help="اسم لقطة لا تُحذف في التدوير (قابلة للتكرار).")

    p = sub.add_parser("apply")
    p.add_argument("--install", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--delete-stale",
        action="store_true",
        help="حذف ملفات الكود التي لم تعد في الإصدار الجديد (بيانات العميل لا تُمس).",
    )

    p = sub.add_parser("restore")
    p.add_argument("--install", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--dry-run", action="store_true")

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
        if args.command == "inspect":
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
            )
        elif args.command == "restore":
            payload = restore(
                _resolved(Path(args.install)),
                _resolved(Path(args.version)),
                dry_run=args.dry_run,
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
