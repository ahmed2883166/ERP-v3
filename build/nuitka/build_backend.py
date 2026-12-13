#!/usr/bin/env python
"""بناء خلفية ERP-v3 كملف تنفيذي مترجم بـNuitka — بلا سورس بايثون مقروء في المخرج.

ما يفعله:
  1. يجمع كل وحدات المشروع (باستثناء الاختبارات) صراحةً — لأن Django يحمّل
     `*.models` و`*.urls` و`*.module_meta` والترحيلات (migrations) عبر
     importlib ديناميكيًا، فلا يراها Nuitka بالتحليل الساكن.
  2. يشغّل Nuitka بـ--standalone على نقطة الدخول build/nuitka/erp_entry.py.
  3. ينسخ ملفات البيانات التي لا يستوردها بايثون: قوالب Django وDRF، وملفات
     static للوحة الإدارة، وترجمات Django (ar)، وقوالب تطبيقات المشروع.
  4. يفحص المخرج: عدد ملفات .py المقروءة، وحجم المخرج، ويطبع تقريرًا.

الاستخدام:
    python build/nuitka/build_backend.py                    # بناء كامل
    python build/nuitka/build_backend.py --jobs 4           # على جهاز متعدد الأنوية
    python build/nuitka/build_backend.py --clean            # يحذف مخرج البناء أولًا
    python build/nuitka/build_backend.py --dry-run          # يطبع أمر Nuitka فقط

تم اختبار الفكرة على لينكس فقط. سكربت ويندوز يستخدم MinGW64 الذي ينزّله
Nuitka عند أول بناء. يمكن اختيار MSVC صراحةً إذا كان مثبتًا.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from pathlib import Path

HERE = Path(__file__).resolve().parent  # build/nuitka
ROOT = HERE.parent.parent  # جذر المستودع
BACKEND = ROOT / "backend"  # backend/
ENTRY = HERE / "erp_entry.py"
DEFAULT_OUT = HERE / "out"

# حزم خارجية تُضمَّن كاملة: أجزاء منها تُستورد ديناميكيًا (قوالب، أوامر،
# backends) فلا يكفي التحليل الساكن.
THIRD_PARTY_PACKAGES = [
    "django",
    "rest_framework",
    "corsheaders",
    "whitenoise",
    "openpyxl",
    "qrcode",
    "dj_database_url",
    "asgiref",
    "sqlparse",
    "psycopg",
    "psycopg_binary",
    "cryptography",
    "cffi",
    "et_xmlfile",
    "typing_extensions",
    "tzdata",
]

# ما لا نريد سحبه داخل الملف التنفيذي (اختبارات ومُهيِّئات بناء) — لا لزوم
# لها في جهاز العميل، وكل وحدة إضافية تكلّف وقت ترجمة.
NOFOLLOW = [
    "*.tests",
    "*.tests.*",
    "*.test",
    "test",
    "unittest",
    "django.test",
    "django.core.management.commands.test",
    "pytest",
    "setuptools",
    "pkg_resources",
    "pip",
    "wheel",
    "tkinter",
    "lib2to3",
    "distutils",
    "doctest",
    "pydoc",
]

# مجلدات غير مصدرية أو مولّدة.
SKIP_DIRS = {"__pycache__", "build", "dist", "staticfiles", "media", "backups", ".git", ".venv", "venv"}


def project_modules(backend: Path) -> list[str]:
    """كل وحدات المشروع القابلة للاستيراد، بلا اختبارات."""
    mods: list[str] = []
    for path in sorted(backend.rglob("*.py")):
        rel = path.relative_to(backend)
        parts = rel.parts
        if any(p in SKIP_DIRS for p in parts):
            continue
        stem = path.stem
        if stem.startswith("test") or stem == "conftest":
            continue
        if "tests" in parts[:-1]:
            continue
        # مجلدات بلا __init__.py ليست حزمًا (سكربتات/إعدادات في الجذر).
        if len(parts) == 1:
            continue
        pkg_dir = path.parent
        ok = True
        cur = pkg_dir
        while cur != backend.parent and cur != backend:
            if not (cur / "__init__.py").exists():
                ok = False
                break
            cur = cur.parent
        if not ok:
            continue
        pkg = ".".join(parts[:-1])
        mods.append(pkg if stem == "__init__" else pkg + "." + stem)
    return sorted(set(mods))


def available(pkg: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(pkg) is not None
    except (ImportError, ValueError):
        return False


def stdlib_names_used_by_vendor() -> list[str]:
    """أسماء وحدات stdlib التي تستوردها حزم الطرف الثالث مباشرة.

    في وضع --vendor-pyc لا يرى Nuitka تلك الاستيرادات (الحزم غير مترجمة)،
    فلازم نضمّنها صراحةً وإلا فشل التشغيل بـModuleNotFoundError.
    """
    import ast
    import sysconfig

    site_root = Path(sysconfig.get_paths()["purelib"])
    names: set[str] = set()
    for pkg in THIRD_PARTY_PACKAGES:
        pkg_dir = site_root / pkg
        if not pkg_dir.is_dir():
            continue
        for src in pkg_dir.rglob("*.py"):
            try:
                tree = ast.parse(src.read_text(encoding="utf-8", errors="ignore"))
            except (SyntaxError, OSError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        names.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names.add(node.module.split(".")[0])
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    # ما نستبعده أصلًا في NOFOLLOW أو لا لزوم له في جهاز العميل.
    skip = set(THIRD_PARTY_PACKAGES) | {
        "__future__",
        "_distutils_hack",
        "test",
        "unittest",
        "pdb",
        "code",
        "rlcompleter",
        "doctest",
        "pydoc",
        "cProfile",
        "profile",
        "pstats",
    }
    return sorted(n for n in names if n in stdlib and n not in skip)


WINDOWS_COMPILER_FLAGS = {"mingw64": "--mingw64", "msvc": "--msvc=latest"}


def build_args(
    out_dir: Path,
    jobs: int,
    clean: bool,
    quiet: bool,
    vendor_pyc: bool = False,
    nuitka_debug: bool = False,
    windows_compiler: str | None = None,
) -> list[str]:
    args: list[str] = [
        "--standalone",
        "--assume-yes-for-downloads",
        "--output-dir=" + str(out_dir),
        "--output-filename=" + ("erp-backend.exe" if os.name == "nt" else "erp-backend"),
        f"--jobs={jobs}",
        "--report=" + str(out_dir / "nuitka-report.xml"),
        "--company-name=Admrail",
        "--product-name=Admrail ERP v3 backend",
        "--file-version=3.0.0.0",
        "--product-version=3.0.0.0",
        "--copyright=Admrail",
    ]
    if windows_compiler:
        args.append(WINDOWS_COMPILER_FLAGS[windows_compiler])
    if clean:
        args.append("--remove-output")
    if quiet:
        args.append("--quiet")
    if nuitka_debug:
        # Diagnostic mode, not a production build.
        args.append("--debug")
    if vendor_pyc:
        for pkg in THIRD_PARTY_PACKAGES:
            args.append("--nofollow-import-to=" + pkg)
            args.append("--nofollow-import-to=" + pkg + ".*")
        import importlib.util

        for name in stdlib_names_used_by_vendor():
            try:
                spec = importlib.util.find_spec(name)
            except (ImportError, ValueError):
                continue
            if spec is None:
                continue
            if spec.submodule_search_locations:
                args.append("--include-package=" + name)
            else:
                args.append("--include-module=" + name)

    for pattern in NOFOLLOW:
        args.append("--nofollow-import-to=" + pattern)

    # Django يحتاج اسم إعداداته في وقت الترجمة (قوالب/أوامر إدارة).
    args.append("--module-parameter=django-settings-module=erp_v3.settings")

    if not vendor_pyc:
        import importlib.util

        for pkg in THIRD_PARTY_PACKAGES:
            try:
                spec = importlib.util.find_spec(pkg)
            except (ImportError, ValueError):
                spec = None
            if spec is None:
                continue
            if spec.submodule_search_locations:  # حزمة
                args.append("--include-package=" + pkg)
                args.append("--include-package-data=" + pkg)
            else:  # وحدة مفردة مثل typing_extensions
                args.append("--include-module=" + pkg)

    for mod in project_modules(BACKEND):
        args.append("--include-module=" + mod)

    # قوالب تطبيقات المشروع (hr/templates) — بيانات لا استيراد.
    for path in BACKEND.rglob("templates"):
        if path.is_dir() and not any(p in SKIP_DIRS for p in path.parts):
            rel = path.relative_to(BACKEND)
            args.append(f"--include-data-dir={path}=./{rel.as_posix()}")

    args.append(str(ENTRY))
    return args


def build_vendor_pyc(dist: Path, out_dir: Path) -> int:
    """ترجمة حزم الطرف الثالث إلى .pyc ونقلها للمخرج (وضع --vendor-pyc).

    الكود المترجم بـNuitka يبقى كود آلة؛ هذا الوضع يخصّ الطرف الثالث فقط
    (Django وDRF وغيرهما) لتقصير وقت البناء. ملفات .pyc قابلة للتفكيك.
    """
    import compileall
    import sysconfig

    site_root = Path(sysconfig.get_paths()["purelib"])
    staging = out_dir / "vendor_pyc"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    import importlib.machinery
    import importlib.metadata

    for pkg in THIRD_PARTY_PACKAGES:
        src = site_root / pkg
        if src.is_dir():
            shutil.copytree(src, staging / pkg, ignore=shutil.ignore_patterns("__pycache__"))
        elif (site_root / (pkg + ".py")).is_file():
            shutil.copy2(site_root / (pkg + ".py"), staging)
        libs = site_root / (pkg + ".libs")
        if libs.is_dir():
            shutil.copytree(libs, dist / libs.name, dirs_exist_ok=True)
    if not compileall.compile_dir(str(staging), quiet=1, force=True, legacy=True, optimize=1, workers=1):
        raise RuntimeError("Could not compile all third-party modules")
    for suffix in importlib.machinery.EXTENSION_SUFFIXES:
        ext = site_root / ("_cffi_backend" + suffix)
        if ext.is_file():
            shutil.copy2(ext, dist / ext.name)
    for package in (*THIRD_PARTY_PACKAGES, "djangorestframework", "django-cors-headers"):
        try:
            dist_meta = importlib.metadata.distribution(package)
        except importlib.metadata.PackageNotFoundError:
            continue
        for entry in dist_meta.files or ():
            if entry.parts and entry.parts[0].endswith(".dist-info") and ".." not in entry.parts:
                src = dist_meta.locate_file(entry)
                if src.is_file():
                    dst = dist.joinpath(*entry.parts)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)

    kept = 0
    for path in sorted(staging.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() in {".py", ".pyi", ".pyw"}:
            path.unlink()
            continue
        rel = path.relative_to(staging)
        dest = dist / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        kept += 1
    shutil.rmtree(staging, ignore_errors=True)
    return kept


def copy_runtime_data(dist: Path) -> list[str]:
    """نسخ قوالب/ستاتيك/ترجمات الحزم إلى المخرج (احتياطي فوق ما ينسخه Nuitka)."""
    import site
    import sysconfig

    copied: list[str] = []
    roots: list[Path] = []
    for p in sys.path:
        cand = Path(p)
        # مسارات لا نملك صلاحية قراءتها (مثل /root على جهاز بناء مشترك) تُتخطى
        # بدل إسقاط البناء كله في خطوة احتياطية بعد نجاح الترجمة والنسخ.
        try:
            if cand.is_dir() and (cand / "django").is_dir():
                roots.append(cand)
                break
        except OSError:
            continue
    if not roots:  # pragma: no cover
        sp = sysconfig.get_paths().get("purelib")
        if sp:
            roots.append(Path(sp))
    for _ in [site.getusersitepackages()]:  # noqa: F841  (إبقاء الاستيراد صريحًا)
        pass

    wanted = ("templates", "static", "locale")
    for root in roots:
        for pkg in ("django", "rest_framework", "corsheaders", "openpyxl", "qrcode"):
            pkg_dir = root / pkg
            if not pkg_dir.is_dir():
                continue
            for d in pkg_dir.rglob("*"):
                if not d.is_dir() or d.name not in wanted:
                    continue
                if "__pycache__" in d.parts:
                    continue
                rel = d.relative_to(root)
                dest = dist / rel
                if dest.exists():
                    continue
                shutil.copytree(d, dest)
                copied.append(str(rel))
    return copied


def scan_python_files(dist: Path) -> tuple[list[Path], list[Path]]:
    py = [p for p in dist.rglob("*") if p.is_file() and p.suffix.lower() in {".py", ".pyw", ".pyi"}]
    pyc = [p for p in dist.rglob("*.pyc") if p.is_file()]
    return py, pyc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 1)))
    ap.add_argument("--windows-compiler", choices=WINDOWS_COMPILER_FLAGS, help="Choose the Windows C toolchain")
    ap.add_argument("--clean", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--skip-data", action="store_true")
    ap.add_argument("--nuitka-debug", action="store_true", help="وضع تشخيص Nuitka للبناء المعملي، ليس للإنتاج")
    ap.add_argument(
        "--vendor-pyc",
        action="store_true",
        help="لا تترجم حزم الطرف الثالث: أرسلها .pyc (أسرع كثير، لكن كودها قابل للتفكيك)",
    )
    opts = ap.parse_args()
    if opts.windows_compiler and sys.platform != "win32":
        ap.error("--windows-compiler requires running the build on Windows")

    out_dir = Path(opts.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    dist = out_dir / "erp_entry.dist"

    args = build_args(
        out_dir,
        opts.jobs,
        opts.clean,
        opts.quiet,
        vendor_pyc=opts.vendor_pyc,
        nuitka_debug=opts.nuitka_debug,
        windows_compiler=opts.windows_compiler,
    )
    cmd = [sys.executable, "-m", "nuitka", *args]
    print(f"[build] modules in project: {len([a for a in args if a.startswith('--include-module=')])}")
    print(f"[build] command length: {len(cmd)} args; out={out_dir}; jobs={opts.jobs}")
    if opts.dry_run:
        arg_path = out_dir / "nuitka-args.txt"
        arg_path.write_text("\n".join(cmd), encoding="utf-8")
        print(f"[build] dry-run: {arg_path}")
        return 0

    t0 = time.time()
    env = dict(os.environ)
    # وحدات المشروع تُستورد بأسمائها المجردة (accounting، core، …) — جذر backend
    # على PYTHONPATH وقت الترجمة حتى يجدها Nuitka.
    env["PYTHONPATH"] = str(BACKEND) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    # Nuitka يفحص إعدادات Django وقت الترجمة (ليكتشف التطبيقات وأوامر الإدارة
    # والميدلوير ديناميكيًا). إعدادات المشروع ترفض العمل بلا DATABASE_URL/SECRET_KEY،
    # فنعطيها قيمًا شكلية للفحص فقط — لا اتصال بقاعدة بيانات في هذه المرحلة.
    env.update(
        DATABASE_URL="postgresql://nuitka:build@127.0.0.1:5432/buildprobe",
        SECRET_KEY="nuitka-build-probe-not-a-real-key",
        DEBUG="true",
        ALLOWED_HOSTS="*",
        ENV_FILE=str(out_dir / "build-probe-does-not-exist.env"),
    )
    # Windows CreateProcess limits its command line to 32,767 UTF-16 code units.
    # Put hundreds of module declarations in Nuitka's project-option comments.
    with TemporaryDirectory(prefix="entry-", dir=out_dir) as tmp:
        entry = Path(tmp) / ENTRY.name
        includes = [
            a
            for a in args[:-1]
            if a.startswith(
                ("--include-module=", "--include-package=", "--include-package-data=", "--nofollow-import-to=")
            )
        ]
        entry.write_text(
            "".join(f"# nuitka-project: {a}\n" for a in includes) + ENTRY.read_text(encoding="utf-8"), encoding="utf-8"
        )
        short_args = [a for a in args[:-1] if a not in includes]
        rc = subprocess.call([sys.executable, "-m", "nuitka", *short_args, str(entry)], cwd=str(BACKEND), env=env)
    elapsed = time.time() - t0
    print(f"[build] nuitka exit={rc} in {elapsed / 60:.1f} min")
    if rc != 0:
        return rc

    if opts.vendor_pyc:
        n = build_vendor_pyc(dist, out_dir)
        print(f"[build] vendored third-party as .pyc: {n} files")
    if not opts.skip_data:
        copied = copy_runtime_data(dist)
        print(f"[build] copied data dirs: {len(copied)}")

    if not (dist / ("erp-backend.exe" if os.name == "nt" else "erp-backend")).is_file():
        raise RuntimeError(f"Executable not found in {dist}")
    py, pyc = scan_python_files(dist)
    total = sum(f.stat().st_size for f in dist.rglob("*") if f.is_file())
    print(f"[build] dist={dist}")
    print(f"[build] size={total / 1024 / 1024:.1f} MB; files={sum(1 for f in dist.rglob('*') if f.is_file())}")
    print(f"[build] readable .py in dist: {len(py)}")
    for p in py[:40]:
        print("   .py:", p.relative_to(dist))
    print(f"[build] .pyc in dist: {len(pyc)}")
    return 1 if py else 0


if __name__ == "__main__":
    raise SystemExit(main())
