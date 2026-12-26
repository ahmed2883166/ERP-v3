#!/usr/bin/env python
"""تجميع مجلد توزيع العميل النهائي من مخرج بناء الخلفية والواجهة المبنية.

المدخل:
  * مخرج `build_backend.py` — مجلد `erp_entry.dist` (خلفية مترجمة).
  * مخرج `npm run build` في `frontend/dist` (واجهة مبنية).

المخرج: مجلد واحد يُنقل للعميل كما هو، وملف التشغيل في جذره:

    AdmrailERP/
      backend/            خلفية مترجمة (erp-backend.exe + مكتباتها)
      frontend/dist/      الواجهة المبنية (index.html + assets)
      license/            license.json + تعليمات الترخيص
      backups/            مجلد قديم للتوافق — النسخ بتتحفظ خارجه (BACKUP_DIR أو %ProgramData%\Admrail\Backups)
      static/ media/ logs/  تُنشأ عند أول تشغيل
      Install-Admrail.cmd  المثبّت (دوسة واحدة، بلا أسئلة، بلا Python)
      install-admrail.ps1  منطقه: يكتب .env بمفاتيح عشوائية لهذا الجهاز
      Start-Admrail.cmd   ملف التشغيل (دوسة واحدة على ويندوز)
      start-admrail.ps1   منطق التشغيل على ويندوز
      start-erp.sh        نفس المنطق على لينكس
      README-AR.txt       تعليمات العميل
      VERSION.txt         الإصدار ونسخة الكود

**الحزمة تُسلَّم بلا `.env`** (إلا بـ`--with-env` لبناء جهاز المالك):
`.env` فيه مفاتيح تشفير الحقول والنسخ، وكتابته وقت البناء تعني أن كل حزمة
تحمل أسرارًا مولّدة على جهاز المالك — فإعادة استخدام نفس ZIP لعميلين تشارك
كل المفاتيح، وفك ZIP فوق تثبيت قائم يمسح `.env` العميل فيصبح ما شُفّر بمفتاحه
غير مقروء ونسخه غير قابلة للاستعادة. المثبّت يكتب `.env` على جهاز العميل.

الفلتر صريح: أي ملف بامتداد سورس أو خريطة سورس يُرفض، والتجميع يفشل ولا
يكمل. الفحص النهائي (verify_package.py) يعيد الفحص على الحزمة المجمّعة.

الاستخدام:
    python build/package/package_client.py \\
        --backend-dist build/nuitka/out/erp_entry.dist \\
        --out dist-package/ERP-v3 \\
        --license license/license.json --zip

ملاحظة: أي مجلد إخراج داخل مجلد البرنامج لازم يكون `dist-package/ERP-v3` بالظبط؛
أي مسار آخر مرفوض بحارس أداة المالك (حماية من مسح مجلد فيه برنامج أو بيانات).
مجلد خارج البرنامج مسموح بأي اسم.
"""

from __future__ import annotations

import argparse
import base64
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
TEMPLATES = HERE / "templates"

# امتدادات سورس أو خرائط سورس لا تدخل الحزمة أبدًا.
BLOCKED_EXT = {
    ".py",
    ".pyi",
    ".pyw",
    ".ts",
    ".tsx",
    ".jsx",
    ".map",
    ".pem",
    ".key",
    # مخلفات الدمج/الباتشات: لا تدخل حزمة عميل أبدًا.
    ".orig",
    ".rej",
    ".bak",
}
BLOCKED_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".idea", ".vscode"}
BLOCKED_NAMES = {".gitignore", ".gitattributes", ".env.example", "nuitka-report.xml", "nuitka-args.txt"}

DEFAULT_VERSION = "3.0.0"


def log(message: str) -> None:
    print(f"[package] {message}", flush=True)


def _is_blocked(relative: Path) -> bool:
    if relative.suffix.lower() in BLOCKED_EXT:
        return True
    if relative.name in BLOCKED_NAMES:
        return True
    return any(part in BLOCKED_DIRS for part in relative.parts)


SOURCEMAP_REF = re.compile(r"[ \t]*(?:/\*#|//#)[ \t]*sourceMappingURL=[^\s*]+[ \t]*(?:\*/)?[ \t]*(?:\r?\n)?")


def strip_sourcemap_refs(root: Path) -> int:
    """حذف تعليقات sourceMappingURL من CSS/JS بعد استبعاد ملفات .map.

    السبب: ملفات .map ممنوعة في الحزمة، وبقاء التعليق الذي يشير إليها يجعل
    `collectstatic` (whitenoise ManifestStaticFilesStorage) يفشل: الملف مذكور
    في CSS ولا وجود له. الحذف هنا يجعل الحزمة متسقة مع فلترها.
    """
    removed = 0
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".css", ".js", ".mjs"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        cleaned = SOURCEMAP_REF.sub("", text)
        if cleaned != text:
            path.write_text(cleaned, encoding="utf-8")
            removed += 1
    return removed


def render_env(database_url: str, port: int) -> str:
    """نص .env من القالب بأسرار عشوائية جديدة (لا يُستدعى إلا لمن يطلبها)."""
    template = (TEMPLATES / "env.template").read_text(encoding="utf-8")
    field_key = generate_field_key()
    backup_key = generate_backup_key()
    while backup_key == field_key:
        backup_key = generate_backup_key()
    values = {
        "__SECRET_KEY__": generate_secret_key(),
        "__FIELD_ENCRYPTION_KEY__": field_key,
        "__BACKUP_ENCRYPTION_KEY__": backup_key,
        "__DATABASE_URL__": database_url,
        "__PORT__": str(port),
    }
    pattern = r"__[A-Z][A-Z0-9_]*?__"
    placeholders = set(re.findall(pattern, template))
    if unknown := placeholders - values.keys():
        raise SystemExit("قالب .env فيه علامات لم تُستبدل: " + ", ".join(sorted(unknown)))
    return re.sub(pattern, lambda match: values[match[0]], template)


def collect_static(out: Path, env_file: Path) -> tuple[bool, str]:
    """تجميع ملفات static وقت التجميع، فلا يحتاجها العميل عند أول تشغيل.

    يُشغَّل الملف التنفيذي المترجم نفسه بإعدادات الحزمة (نفس .env الذي سيستخدمه
    العميل). collectstatic لا يتصل بقاعدة البيانات، فلا يشترط قاعدة حيّة هنا.
    """
    exe = out / "backend" / ("erp-backend.exe" if os.name == "nt" else "erp-backend")
    env = dict(os.environ)
    env.update(
        {
            "ENV_FILE": str(env_file),
            "ERP_STATIC_ROOT": str(out / "static"),
            "ERP_MEDIA_ROOT": str(out / "media"),
            "BACKUP_DIR": str(out / "backups"),
            "DJANGO_SETTINGS_MODULE": "erp_v3.settings",
        }
    )
    try:
        result = subprocess.run(
            [str(exe), "collectstatic", "--noinput"],
            cwd=str(out),
            env=env,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        return False, f"تعذّر تشغيل collectstatic: {exc}"
    if result.returncode != 0:
        return False, (result.stdout or "") + (result.stderr or "")
    return True, ""


def copy_tree(source: Path, destination: Path) -> tuple[int, list[str]]:
    """نسخ شجرة مع الفلتر الصريح. يرجع (عدد الملفات المنسوخة، الملفات المرفوضة)."""
    copied = 0
    rejected: list[str] = []
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if path.is_dir():
            continue
        if _is_blocked(relative):
            rejected.append(str(relative))
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied += 1
    return copied, rejected


def generate_secret_key() -> str:
    """مفتاح Django: 50 بايت عشوائي بصيغة URL-safe."""
    return secrets.token_urlsafe(50)


def generate_backup_key() -> str:
    """مفتاح Fernet (32 بايت base64) لتشفير النسخ الاحتياطية — صيغة backup/crypto.py."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def generate_field_key() -> str:
    """مفتاح Fernet (32 بايت base64) لتشفير الحقول الحساسة — مستقل عن مفتاح النسخ."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# ------------------------------------------------ حارس مجلد الحزمة
# المجلد الناتج يُمسح ويُعاد بناؤه. مسحه خطأً يعني فقدان برنامج أو بيانات عميل،
# فالمسار يُفحص قبل أي حذف: مسارات النظام، ومجلد البرنامج، وأي مجلد فيه
# backend/data/.env/pgdata/backups مرفوضة — ولو كان المسار حزمة سابقة فحسب
# يُقبل بعد تأكيد صريح (كتابة اسم المجلد أو --force في تشغيل بلا طرفية).
DATA_MARKERS = {
    "backend",
    "data",
    "pgdata",
    "backups",
    "versions",
    "client.json",
    "license",
    "media",
    "manage.py",
    ".venv",
    ".env",
}
# داخل المستودع: هذا المسار وحده مسموح كمخرج حزمة (مخرج البناء الافتراضي).
ALLOWED_IN_REPO = Path("dist-package") / "ERP-v3"
PROTECTED_ENV = ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE")


class OutputPathError(Exception):
    """مسار ناتج مرفوض — الرسالة عربية وتُعرض كما هي."""


def looks_like_package(path: Path) -> bool:
    """حزمة عميل سابقة: system/client.json أو VERSION.txt في الجذر."""
    return (path / "system" / "client.json").is_file() or (path / "VERSION.txt").is_file()


def assert_output_path(out: Path, *, allow_replace: bool = False) -> Path:
    """يرفض المسارات الخطرة قبل أي مسح. يُعيد المسار الكامل عند القبول."""
    target = out.expanduser().resolve()
    if target.parent == target:
        raise OutputPathError(f"ممنوع استخدام جذر قرص كمكان للحزمة: {target}")
    protected = {Path("/").resolve(), Path("/usr").resolve(), Path("/etc").resolve(), Path("/var").resolve()}
    for name in PROTECTED_ENV:
        value = os.environ.get(name)
        if value:
            protected.add(Path(value).expanduser().resolve())
    try:
        protected.add(Path.home().resolve())
    except RuntimeError:
        pass
    if target in protected:
        raise OutputPathError(f"ممنوع المسح في مجلد نظام أو مجلد مستخدم: {target}")
    repo = ROOT.resolve()
    if target == repo or repo.is_relative_to(target):
        raise OutputPathError(f"المسار يحتوي مجلد البرنامج نفسه — المسح مرفوض: {target}")
    # داخل المستودع: مسار واحد مسموح فقط، وهو مخرج البناء الافتراضي.
    if target.is_relative_to(repo):
        allowed = (repo / ALLOWED_IN_REPO).resolve()
        if os.path.normcase(str(target)) != os.path.normcase(str(allowed)):
            raise OutputPathError(
                f"داخل مجلد البرنامج مسار واحد مسموح فقط: {allowed}\nأي مجلد آخر مرفوض: {target}"
            )
    if target.exists():
        if not target.is_dir():
            raise OutputPathError(f"المسار ملف لا مجلد: {target}")
        children = {child.name.lower() for child in target.iterdir()}
        dangerous = sorted(children & DATA_MARKERS)
        if dangerous:
            raise OutputPathError(f"المجلد فيه برنامج أو بيانات ({'، '.join(dangerous)}) — لن يُمسح: {target}")
        # حزمة أداة المالك تضع أسرارها وبياناتها داخل system\: .env (مفاتيح
        # العميل)، وversions (لقطات الرجوع)، وpgdata. وجود أي منها = تثبيت
        # حي، ومسحه يمسح مفاتيح العميل ونقاط رجوعه — ولا يُستثنى منه
        # --replace، لأن إعادة البناء فوق تثبيت قائم ليست مسار ترقية.
        live = [name for name in (".env", "versions", "pgdata") if (target / "system" / name).exists()]
        if live:
            raise OutputPathError(
                "المجلد تثبيت حي فيه (system\\" + "، system\\".join(live) + ") — لن يُمسح. "
                "استخدم مسار الترقية لا إعادة البناء فوق تثبيت قائم."
            )
        non_empty = any(True for _ in target.iterdir())
        if non_empty and not looks_like_package(target) and not allow_replace:
            raise OutputPathError(
                f"المجلد موجود وفيه ملفات وليس حزمة سابقة — لن يُمسح: {target}\n"
                "اختر مجلدًا جديدًا أو فاضيًا، أو استخدم --force بعد التأكد."
            )
    return target


def confirm_replace(target: Path) -> bool:
    """تأكيد صريح بإعادة بناء حزمة موجودة: كتابة اسم المجلد. بلا طرفية = لا."""
    if not sys.stdin.isatty():
        log(f"الحزمة موجودة: {target} — أعد التشغيل بـ--force لإعادة بنائها.")
        return False
    print(f"المجلد ده موجود وهيتم مسحه وإعادة بنائه:\n  {target}", file=sys.stderr)
    answer = input(f"اكتب اسم المجلد ({target.name}) للتأكيد: ").strip()
    return answer == target.name


def write_env(out: Path, *, database_url: str, port: int, force: bool) -> bool:
    """يكتب `.env` داخل الحزمة — **اختياري، لبناء جهاز المالك وحده**.

    الافتراضي أن الحزمة تُسلَّم بلا `.env` (انظر ترويسة الملف): الأسرار
    تُولَّد على جهاز العميل في المثبّت. استخدامه للتسليم يشارك مفاتيح جهاز
    المالك مع كل عميل، ويمسح مفاتيح العميل عند فك ZIP فوق تثبيت قائم.
    """
    env_path = out / ".env"
    if env_path.exists() and not force:
        log(".env موجود — أُبقي كما هو (استخدم --force لتوليد أسرار جديدة)")
        return False
    env_path.write_text(render_env(database_url, port), encoding="utf-8")
    log(".env كُتب بأسرار مولّدة (بناء جهاز المالك — لا يُسلَّم للعميل)")
    return True


# ملفات التشغيل والمثبّت: تُنسخ كما هي. المثبّت كان يُكتب ولا يدخل الحزمة،
# فيبقى التثبيت النظيف على العميل بلا معالج: PostgreSQL وقاعدة و.env يدويًا.
LAUNCHER_FILES = (
    "Start-Admrail.cmd",
    "start-admrail.ps1",
    "start-erp.sh",
    "Install-Admrail.cmd",
    "install-admrail.ps1",
    "install-answer.ini.example",
    "README-INSTALL-AR.txt",
    # فحص البصمة على جهاز العميل بلا Python (Get-FileHash).
    "Check-Package.cmd",
    "Check-Package.ps1",
    # إلغاء التثبيت: البرنامج فقط افتراضيًا، وقاعدة البيانات بخيار صريح.
    "Uninstall-Admrail.cmd",
    "uninstall-admrail.ps1",
)

# ملفات تُنسخ من جذر المستودع لا من templates: مجدول النسخ يعيش في الجذر لأن
# أداة المالك وREADME يشيرون إليه هناك، ولازم يدخل الحزمة بنفس الاسم — بدونه
# لا تُسجَّل مهمة النسخ على جهاز العميل أصلًا، والميزة تبقى على الورق.
ROOT_LAUNCHER_FILES = ("install-backup-scheduler.ps1",)


def write_launchers(out: Path) -> None:
    for name in LAUNCHER_FILES:
        source = TEMPLATES / name
        if not source.is_file():
            raise SystemExit(f"ملف قالب ناقص في build/package/templates: {name}")
        target = out / name
        shutil.copy2(source, target)
        if name.endswith(".sh"):
            target.chmod(0o755)
    for name in ROOT_LAUNCHER_FILES:
        source = ROOT / name
        if not source.is_file():
            raise SystemExit(f"ملف ناقص في جذر المستودع: {name}")
        shutil.copy2(source, out / name)
        log(f"ملف من جذر المستودع كُتب في الحزمة: {name}")
    # البوابة تُشغَّل هنا لا في الفحص اليدوي فقط: ملف .ps1 فقد BOM في دمج
    # سابق ووصل إلى رن ويندوز، فسقط المثبّت قبل أن يبدأ. البناء نفسه يفشل الآن.
    sys.path.insert(0, str(HERE))
    import verify_package as _vp  # noqa: PLC0415  (نفس مجلد الأدوات)

    problems = _vp.check_script_encoding(out)
    if problems:
        for problem in problems:
            log(f"مشكلة ترميز: {problem}")
        raise SystemExit("التجميع أُوقف: سكربت في الحزمة يُقرأ بترميز خطأ على ويندوز.")
    log("ملفات التشغيل والمثبّت كُتبت (ترميزها سليم)")


def write_readmes(out: Path, *, version: str, has_license: bool) -> None:
    shutil.copy2(TEMPLATES / "README-AR.txt", out / "README-AR.txt")
    license_dir = out / "license"
    license_dir.mkdir(exist_ok=True)
    shutil.copy2(TEMPLATES / "license" / "README-AR.txt", license_dir / "README-AR.txt")
    for name in ("static", "media", "backups", "logs"):
        (out / name).mkdir(exist_ok=True)
    # النسخ ما بتتخزنش هنا: المجلد ده جوه مجلد البرنامج، ومجلد البرنامج
    # بيتبدل عند التحديث أو يتشال عند إعادة التثبيت (قاعدة أحمد: النسخ
    # خارجه «إجباري»). المجلد بيفضل موجود للتوافق ومعاه ورقة تقول الحقيقة.
    (out / "backups" / "README-AR.txt").write_text(
        "مجلد النسخ الاحتياطية ما بقاش هنا: النسخ بتتحفظ خارج مجلد البرنامج\n"
        "(%ProgramData%\\Admrail\\Backups افتراضيًا، أو المجلد اللي بتضبطه\n"
        "BACKUP_DIR في .env) — عشان مجلد البرنامج بيتبدل عند التحديث أو يتشال\n"
        "عند إعادة التثبيت، فالنسخ جواه تضيع معاه. مكان النسخ الفعلي ظاهر في\n"
        "شاشة النسخ الاحتياطي. النسخ مشفّرة بمفتاح BACKUP_ENCRYPTION_KEY في\n"
        ".env — بدونه لا تُستعاد أي نسخة.\n",
        encoding="utf-8",
    )
    version_text = (
        "Admrail ERP v3 — نسخة العميل\n"
        f"الإصدار: {version}\n"
        f"نسخة الكود: {git_commit()}\n"
        f"تاريخ التجميع: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"الترخيص: {'موجود' if has_license else 'غير موجود — لن يعمل البرنامج قبل إضافة license/license.json'}\n"
    )
    (out / "VERSION.txt").write_text(version_text, encoding="utf-8")


def place_license(out: Path, license_path: Path | None) -> bool:
    """نسخ ملف الترخيص داخل الحزمة إن مُرّر، وإلا إبقاء ما هو موجود."""
    target = out / "license" / "license.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    if license_path is not None:
        shutil.copy2(license_path, target)
        log(f"الترخيص نُسخ: {license_path} → license/license.json")
        return True
    if target.is_file():
        log("license/license.json موجود مسبقًا — أُبقي")
        return True
    log("تنبيه: لا يوجد license/license.json — الحزمة لن تشتغل قبل إصدار ترخيص ووضعه في مجلد license")
    return False


def zip_package(out: Path) -> Path:
    """أرشيف ZIP للمجلد كاملًا (بمجلده الأعلى) للنقل على فلاشة."""
    archive = out.parent / f"{out.name}.zip"
    if archive.exists():
        archive.unlink()
    shutil.make_archive(str(archive.with_suffix("")), "zip", root_dir=out.parent, base_dir=out.name)
    log(f"ZIP: {archive} ({archive.stat().st_size / 1024 / 1024:.1f} MB)")
    return archive


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="تجميع مجلد توزيع العميل من مخرج البناء والواجهة.")
    ap.add_argument("--backend-dist", required=True, help="مجلد erp_entry.dist من build_backend.py")
    ap.add_argument("--frontend-dist", default=str(ROOT / "frontend" / "dist"), help="مجلد frontend/dist")
    ap.add_argument("--out", required=True, help="مجلد التوزيع الناتج (يُنشأ أو يُفرَّغ)")
    ap.add_argument("--license", default="", help="ملف license.json لإصداره مع الحزمة")
    ap.add_argument(
        "--database-url",
        default="",
        help="عنوان قاعدة البيانات لبناء جهاز المالك (--with-env). لا قيمة افتراضية بكلمة سر مثال.",
    )
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--version", default=DEFAULT_VERSION)
    ap.add_argument("--zip", action="store_true", help="إنشاء أرشيف ZIP بجوار المجلد")
    ap.add_argument("--force", action="store_true", help="إعادة إنشاء .env بأسرار جديدة (يفقد إعداد العميل)")
    ap.add_argument(
        "--with-env",
        action="store_true",
        help=(
            "اكتب .env داخل الحزمة بأسرار مولّدة — لبناء جهاز المالك وحده. "
            "لا تستخدمه لحزمة تُسلَّم: المثبّت يكتب .env على جهاز العميل."
        ),
    )
    ap.add_argument(
        "--replace",
        action="store_true",
        help="إعادة بناء حزمة موجودة (مسح المجلد). يُطلب التأكيد بكتابة اسم المجلد في تشغيل تفاعلي.",
    )
    opts = ap.parse_args(argv)

    backend_dist = Path(opts.backend_dist).expanduser().resolve()
    frontend_dist = Path(opts.frontend_dist).expanduser().resolve()
    out = Path(opts.out).expanduser().resolve()

    exe_name = "erp-backend.exe" if os.name == "nt" else "erp-backend"
    if not (backend_dist / exe_name).is_file():
        raise SystemExit(f"مخرج البناء لا يحوي {exe_name}: {backend_dist} — شغّل build_backend.py أولًا.")
    if not (frontend_dist / "index.html").is_file():
        raise SystemExit(f"الواجهة المبنية غير موجودة: {frontend_dist} — شغّل npm run build في frontend أولًا.")

    try:
        out = assert_output_path(out, allow_replace=opts.replace)
    except OutputPathError as exc:
        raise SystemExit(str(exc)) from exc
    if out.exists() and looks_like_package(out) and not opts.replace:
        if not confirm_replace(out):
            raise SystemExit("أُلغيت إعادة البناء — لم يُمسح شيء.")
    if out.exists():
        log(f"مسح الحزمة السابقة: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True)

    log(f"نسخ الخلفية المترجمة من {backend_dist}")
    backend_count, backend_rejected = copy_tree(backend_dist, out / "backend")
    log(f"نسخ الواجهة من {frontend_dist}")
    frontend_count, frontend_rejected = copy_tree(frontend_dist, out / "frontend" / "dist")
    log(f"ملفات: خلفية {backend_count} — واجهة {frontend_count}")
    for name, rejected in (("الخلفية", backend_rejected), ("الواجهة", frontend_rejected)):
        if rejected:
            log(f"ملفات مرفوضة من {name}: {len(rejected)} (سورس/خرائط) — لن تدخل الحزمة")
            for item in rejected[:10]:
                log(f"  مرفوض: {item}")

    write_launchers(out)
    has_license = place_license(out, Path(opts.license).expanduser() if opts.license else None)
    if opts.with_env:
        if not (opts.database_url or "").strip():
            raise SystemExit(
                "بناء جهاز المالك (--with-env) يحتاج --database-url صريحًا — لا قيمة افتراضية بكلمة سر مثال."
            )
        write_env(out, database_url=opts.database_url, port=opts.port, force=opts.force)
    else:
        log("الحزمة بلا .env (المثبّت Install-Admrail.cmd يكتبه على جهاز العميل بمفاتيح عشوائية)")
    write_readmes(out, version=opts.version, has_license=has_license)

    stripped = strip_sourcemap_refs(out)
    if stripped:
        log(f"حُذفت تعليقات sourceMappingURL من {stripped} ملفًا (ملفات .map مستبعدة من الحزمة)")
    # collectstatic يحتاج مفاتيح صالحة، فيأخذها من ملف إعداد مؤقت **خارج**
    # الحزمة يُحذف بعد الانتهاء — فلا يبقى أي سر في الحزمة.
    build_env_dir = Path(tempfile.mkdtemp(prefix="admrail-build-"))
    build_env = build_env_dir / ".env"
    build_env.write_text(render_env(opts.database_url, opts.port), encoding="utf-8")
    try:
        static_ok, static_error = collect_static(out, build_env)
    finally:
        shutil.rmtree(build_env_dir, ignore_errors=True)
    if static_ok:
        log("ملفات static جُهّزت وقت التجميع (لا يحتاجها العميل عند أول تشغيل)")
    else:
        log(
            f"تنبيه: collectstatic فشل وقت التجميع — سيعيد ملف التشغيل المحاولة عند العميل: {static_error.strip()[-400:]}"
        )

    sys.path.insert(0, str(HERE))
    import verify_package  # noqa: PLC0415  (نفس مجلد الأدوات)

    # البصمة تُحسب بعد اكتمال كل الملفات (بعد collectstatic) وقبل الضغط.
    fingerprint = verify_package.write_fingerprint(out)
    log(f"بصمة الحزمة كُتبت: {fingerprint.name}")

    problems = verify_package.scan_forbidden(out) + verify_package.scan_secrets(out)
    if problems:
        for problem in problems:
            log(f"مشكلة: {problem}")
        raise SystemExit("التجميع أُوقف: الحزمة تحوي سورسًا أو أسرارًا (انظر الأعلى).")

    total = sum(path.stat().st_size for path in out.rglob("*") if path.is_file())
    files = sum(1 for path in out.rglob("*") if path.is_file())
    log(f"الحزمة جاهزة: {out}")
    log(f"الحجم: {total / 1024 / 1024:.1f} MB — ملفات: {files}")
    log("المحتوى: " + ", ".join(sorted(p.name for p in out.iterdir())))
    if opts.zip:
        zip_package(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
