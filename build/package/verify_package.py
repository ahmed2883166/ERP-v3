#!/usr/bin/env python
"""قائمة تحقق لحزمة العميل: لا سورس، لا أسرار، هيكل مكتمل، ترخيص سليم، وتشغيل فعلي.

يُستدعى من مكانين:
  * package_client.py — قبل إعلان نجاح التجميع (فحص السورس والأسرار).
  * يدويًا — على الحزمة المجمّعة قبل تسليمها للعميل:

        python build/package/verify_package.py --dir dist-package/ERP-v3
        python build/package/verify_package.py --dir dist-package/ERP-v3 \\
            --smoke --database-url postgresql://erp:x@127.0.0.1:5432/erp_smoke

`--smoke` يشغّل الحزمة فعلًا: فحص الترخيص، ثم migrate على قاعدة **مخصصة
للتجربة**، ثم ينشئ شركة ومديرها التجاريين بأمر `create_company_admin`، ثم
الخادم، ثم يطلب الصفحة والأصول ويسجّل دخولًا بحساب المدير للتأكد أنه يعطي
جلسة فعلية (تحدي MFA = فشل، لأنه لا يثبت دخول مدير شركة). لا تشغّله على قاعدة عميل.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import hashlib
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
BACKEND_SRC = ROOT / "backend"

FORBIDDEN_EXT = {".py", ".pyi", ".pyw", ".ts", ".tsx", ".jsx", ".map"}
FORBIDDEN_DIRS = {".git"}
FORBIDDEN_NAMES = {".gitignore", ".gitattributes", ".env.example"}

SECRET_PATTERNS = {
    "مفتاح خاص": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "كلمة سر قاعدة البيانات الافتراضية": re.compile(r"postgres(?:ql)?://[^\s:@]+:erp-secret@"),
    "مفتاح سري نائب": re.compile(r"change-me-to-a-long-random-secret|dev-only-insecure-key-change-me"),
    "مفتاح AWS": re.compile(r"AKIA[0-9A-Z]{16}"),
    "رمز GitHub": re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    "رمز Slack": re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    "مفتاح OpenAI": re.compile(r"sk-[A-Za-z0-9]{32,}"),
    # مفاتيح البرنامج نفسه: كانت خارج الفحص تمامًا، وهي أخطر ما يمكن أن
    # يتسرب — مفتاح تشفير الحقول (الرقم القومي والحساب البنكي) ومفتاح
    # تشفير النسخ الاحتياطية (بدونه لا تُستعاد أي نسخة).
    "مفتاح تشفير الحقول": re.compile(r"FIELD_ENCRYPTION_KEY\s*[=:]\s*[A-Za-z0-9_\-+/=]{40,}"),
    "مفتاح تشفير النسخ": re.compile(r"BACKUP_ENCRYPTION_KEY\s*[=:]\s*[A-Za-z0-9_\-+/=]{40,}"),
    "SECRET_KEY حقيقي": re.compile(r"SECRET_KEY\s*[=:]\s*[A-Za-z0-9_\-]{40,}"),
    # client.json في حزمة الأداة يحمل كلمة سر دور قاعدة البيانات نصًّا.
    "كلمة سر قاعدة البيانات في ملف": re.compile(
        r"\"db_password\"\s*:\s*\"[^\"\s]{4,}\"|\"password\"\s*:\s*\"[^\"\s]{4,}\""
    ),
    "مفتاح الترخيص الخاص": re.compile(r"private-key\.json|owner-license-key\.enc"),
}

# كل ملف يُفحص بايتات، والملفات النصية حتى حجم أكبر: تخطي الملفات الكبيرة
# والثنائيات كان يترك أسرارًا بلا فحص.
MAX_SCAN_BYTES = 16 * 1024 * 1024



def exe_path(root: Path) -> Path:
    return root / "backend" / ("erp-backend.exe" if os.name == "nt" else "erp-backend")


def _iter_files(root: Path):
    for path in root.rglob("*"):
        if path.is_file():
            yield path


def scan_forbidden(root: Path) -> list[str]:
    """أي ملف سورس أو خريطة سورس أو مستودع git داخل الحزمة = فشل."""
    problems: list[str] = []
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if path.is_dir() and relative.name in FORBIDDEN_DIRS:
            problems.append(f"مجلد ممنوع: {relative}")
        if not path.is_file():
            continue
        if relative.suffix.lower() in FORBIDDEN_EXT:
            problems.append(f"ملف سورس/خريطة داخل الحزمة: {relative}")
        if relative.name in FORBIDDEN_NAMES:
            problems.append(f"ملف مستودع داخل الحزمة: {relative}")
    return problems


def scan_secrets(root: Path) -> list[str]:
    """فحص أسرار في **كل** ملفات الحزمة: نصًّا وثنائيًّا، وبحجم أكبر.

    كان الفحص يتخطى الملفات ≥2MB والثنائيات، وأنماطه لا تشمل مفاتيح البرنامج
    (تشفير الحقول والنسخ) ولا كلمة سر القاعدة في client.json — فيمرّ أخطر ما
    يمكن أن يتسرب. القراءة بايتات: سرّ مدفون في ملف تنفيذي أو في سجل ثنائي
    يظهر كما يظهر في نص.
    """
    problems: list[str] = []
    for path in _iter_files(root):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MAX_SCAN_BYTES:
            problems.append(f"ملف أكبر من حد الفحص — لم يُفحص: {path.relative_to(root)}")
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(text):
                problems.append(f"{label} في {path.relative_to(root)}")
    return problems


# ترميز السكربتات التي تُشحن للعميل — عطل حقيقي أوقف تثبيتًا كاملًا:
#   * PowerShell 5.1 يقرأ ملف .ps1 بلا BOM بترميز النظام المحلي (ANSI)، فالعربي
#     يتحول رمزًا ويسقط المحلل عند أول رسالة عربية.
#   * cmd.exe لا يحب BOM في .cmd/.bat: يظهر في أول سطر ويتكسر @echo off.
#   * bash يقرأ .sh كـUTF-8 بلا BOM، والـBOM يصبح جزءًا من أول أمر.
SCRIPT_RULES = {
    ".ps1": "ps1",
    ".psm1": "ps1",
    ".cmd": "batch",
    ".bat": "batch",
    ".sh": "shell",
}


def check_script_encoding(root: Path) -> list[str]:
    """يفشل على سكربت يُشحن وترميزه يكسر العميل قبل أن يُقرأ سطر واحد."""
    problems: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        kind = SCRIPT_RULES.get(path.suffix.lower())
        if kind is None:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        has_bom = raw.startswith(b"\xef\xbb\xbf")
        body = raw[3:] if has_bom else raw
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"سكربت ليس UTF-8: {path.relative_to(root)}")
            continue
        non_ascii = any(ord(ch) > 127 for ch in text)
        relative = path.relative_to(root)
        # .ps1: BOM شرط دائم، لا يعتمد على وجود عربي الآن. ملف بلا BOM يُقرأ
        # بترميز النظام عند PowerShell 5.1، وأول إضافة عربية لاحقًا تسقط
        # التثبيت عند العميل — وهذا ما حدث فعلًا (رن ويندوز فشل عند سطر عربي).
        if kind == "ps1" and not has_bom:
            problems.append(
                f"PowerShell بلا BOM (PowerShell 5.1 يقرأه بترميز النظام فيسقط عند أول نص عربي): {relative}"
            )
        if kind == "batch" and has_bom:
            problems.append(f"ملف دفعي بـBOM (يكسر أول سطر في cmd.exe): {relative}")
        # .cmd/.bat: يبقى ASCII. العربي يُطبع من سكربت PowerShell المجاور
        # (فيه BOM)، لأن cmd.exe يقرأ الملف بصفحة ترميز النظام.
        if kind == "batch" and non_ascii:
            problems.append(f"ملف دفعي فيه نص غير إنجليزي (اكتب العربي في سكربت PowerShell المجاور): {relative}")
        if kind == "shell" and has_bom:
            problems.append(f"سكربت شل بـBOM (يصبح جزءًا من أول أمر): {relative}")
    return problems


FINGERPRINT_NAME = "PACKAGE-FINGERPRINT.txt"
FINGERPRINT_HEADER = (
    "# Admrail ERP v3 - بصمة الحزمة",
    "# sha256  path (مسار نسبي من جذر الحزمة)",
    "# أي اختلاف في ملف يعني أن الحزمة تغيّرت بعد خروجها من المورّد.",
)


def compute_fingerprint(root: Path) -> dict[str, str]:
    """بصمة SHA-256 لكل ملف في الحزمة، بمسارات نسبية بشرطة مائلة."""
    digests: dict[str, str] = {}
    for path in _iter_files(root):
        if path.name == FINGERPRINT_NAME:
            continue
        relative = path.relative_to(root).as_posix()
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        digests[relative] = digest.hexdigest()
    return digests


def write_fingerprint(root: Path) -> Path:
    """يكتب PACKAGE-FINGERPRINT.txt في جذر الحزمة (يُستبدل لو موجود)."""
    target = root / FINGERPRINT_NAME
    lines = list(FINGERPRINT_HEADER)
    for relative, digest in sorted(compute_fingerprint(root).items()):
        lines.append(f"{digest}  {relative}")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def read_fingerprint(root: Path) -> dict[str, str]:
    path = root / FINGERPRINT_NAME
    if not path.is_file():
        return {}
    expected: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([0-9a-fA-F]{64})\s+(.+)$", line)
        if match:
            expected[match.group(2).strip()] = match.group(1).lower()
    return expected


def check_fingerprint(root: Path) -> list[str]:
    """يقارن الحزمة الحالية ببصمتها. الغياب تحذير، والاختلاف فشل."""
    expected = read_fingerprint(root)
    if not expected:
        return []
    actual = compute_fingerprint(root)
    problems: list[str] = []
    for relative in sorted(expected):
        if relative not in actual:
            problems.append(f"مفقود من الحزمة: {relative}")
        elif actual[relative] != expected[relative]:
            problems.append(f"تغيّر بعد البصمة: {relative}")
    for relative in sorted(actual):
        if relative not in expected:
            problems.append(f"ملف غير موجود في البصمة: {relative}")
    return problems


def read_env(path: Path) -> dict[str, str]:
    """قراءة .env بنفس قواعد الخلفية: KEY=VALUE، # تعليق، علامات تنصيص حول القيمة."""
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def check_env(values: dict[str, str]) -> list[str]:
    """إعدادات لا يعمل العميل بدونها — كل واحدة صادت عطلًا حقيقيًا في التشغيل."""
    problems: list[str] = []

    def fail(message: str) -> None:
        problems.append(message)

    database_url = values.get("DATABASE_URL", "")
    if not database_url.startswith(("postgres://", "postgresql://")):
        fail("DATABASE_URL غير مضبوط أو ليس PostgreSQL")
    if "CHANGE_ME" in database_url.upper() or "CHANGEME" in database_url.upper():
        fail("DATABASE_URL يحمل CHANGE_ME — الحزمة تُسلَّم بعنوان قاعدة نائب فلن تتصل")

    allowed_hosts = values.get("ALLOWED_HOSTS", "").strip()
    if not allowed_hosts:
        fail("ALLOWED_HOSTS فارغة — الخلفية ترفض التشغيل عند DEBUG=false")
    elif "*" in allowed_hosts:
        fail("ALLOWED_HOSTS فيها * — الخادم يقبل أي اسم نطاق، وهذا ممنوع في الإنتاج")

    if not values.get("FIELD_ENCRYPTION_KEY", "").strip():
        fail("FIELD_ENCRYPTION_KEY فارغ — الحقول الحساسة (الرقم القومي/الحساب البنكي) لا تُشفَّر")

    secret = values.get("SECRET_KEY", "")
    if (
        len(secret) < 32
        or "CHANGE" in secret.upper()
        or secret
        in {
            "dev-only-insecure-key-change-me",
            "change-me-to-a-long-random-secret",
        }
    ):
        fail("SECRET_KEY قصير أو نائب — الخلفية ترفض التشغيل في الإنتاج")

    if not values.get("BACKUP_ENCRYPTION_KEY", "").strip():
        fail("BACKUP_ENCRYPTION_KEY فارغ — كل نسخة احتياطية سترفض العمل")

    if values.get("DEBUG", "false").strip().lower() in ("1", "true", "yes"):
        fail("DEBUG=true في حزمة عميل — يجب أن تكون false")

    # البوابة تُفرض من الكود في حزمة العميل (ERP_CLIENT_PACKAGE)، وهذا فحص
    # ثانٍ: لا تُسلَّم حزمة تحمل مفتاح إيقاف في ملف يملكه العميل.
    if values.get("LICENSE_ENFORCEMENT", "on").strip().lower() not in ("on", "true", "1", "yes"):
        fail("LICENSE_ENFORCEMENT ليس on — البوابة تُفتح بمفتاح في ملف العميل")

    if values.get("SECURE_COOKIES", "").strip().lower() not in ("false", "0", "no", "off"):
        fail("SECURE_COOKIES يجب أن تكون false على HTTP محلي، وإلا لا يُرسل المتصفح كوكي الجلسة")

    samesite = values.get("SESSION_COOKIE_SAMESITE", "").strip()
    if samesite.lower() != "lax":
        # CORS_ALLOWED_ORIGINS المضبوطة تجعل الافتراضي None، وSameSite=None بلا Secure
        # يعني أن المتصفح يرفض الكوكي ولا يعمل تسجيل الدخول على HTTP.
        fail("SESSION_COOKIE_SAMESITE يجب أن تكون Lax صراحةً، وإلا رفض المتصفح كوكي الجلسة على HTTP")

    if not values.get("CORS_ALLOWED_ORIGINS", "").strip():
        fail("CORS_ALLOWED_ORIGINS فارغة — الخلفية ترفض التشغيل عند DEBUG=false")

    try:
        port = int(values.get("PORT", "8000"))
        if not 1024 <= port <= 65535:
            raise ValueError
    except ValueError:
        fail("PORT ليس رقم منفذ صالحًا")
    return problems


SECRET_CONFIG_KEYS = {
    "db_password",
    "password",
    "admin_password",
    "secret_key",
    "field_encryption_key",
    "backup_encryption_key",
    "private_key",
    "token",
    "api_key",
}


def check_client_config(root: Path) -> list[str]:
    """إعدادات الحزمة (client.json) لا تحمل سرًّا: لا كلمة سر ولا مفتاح ولا توكن.

    القرار: الحزمة تحمل كودًا فقط. كلمة سر القاعدة والمفاتيح تُولَّد على جهاز
    العميل وقت التثبيت وتُحفظ في .env المقفول هناك — فالحزمة لا تحتاج تشفيرًا،
    ولا تكشف شيئًا لو نسخها أحد أو أرسلها في إيميل.
    """
    problems: list[str] = []
    for path in root.rglob("client.json"):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        except json.JSONDecodeError:
            problems.append(f"client.json غير مقروء: {path.relative_to(root)}")
            continue
        if not isinstance(data, dict):
            problems.append(f"client.json ليس كائنًا: {path.relative_to(root)}")
            continue
        for key, value in data.items():
            lowered = str(key).lower()
            if lowered in SECRET_CONFIG_KEYS or "password" in lowered or "secret" in lowered:
                problems.append(
                    f"سر داخل إعدادات الحزمة: {path.relative_to(root)} ← {key} (يُولَّد على جهاز العميل)"
                )
            elif isinstance(value, str) and "postgres" in value and "@" in value and ":" in value.split("@")[0]:
                problems.append(f"رابط قاعدة بكلمة سر داخل الحزمة: {path.relative_to(root)} ← {key}")
    return problems


def check_structure(root: Path) -> list[str]:
    problems: list[str] = []
    required = [
        ("backend/erp-backend(.exe)", exe_path(root).is_file()),
        ("frontend/dist/index.html", (root / "frontend" / "dist" / "index.html").is_file()),
        # المثبّت داخل الحزمة: بدونه التثبيت النظيف يبقى يدويًا بالكامل.
        ("Install-Admrail.cmd", (root / "Install-Admrail.cmd").is_file()),
        ("install-admrail.ps1", (root / "install-admrail.ps1").is_file()),
        # مجدول النسخ: المثبّت بيشغّله ليجدول مهمة النسخ. غيابه = النسخ التلقائي
        # على الورق فقط، والمثبّت يقول للعميل «أعد بناء الحزمة» بلا فايدة.
        ("install-backup-scheduler.ps1", (root / "install-backup-scheduler.ps1").is_file()),
        ("license/", (root / "license").is_dir()),
        ("backups/", (root / "backups").is_dir()),
        ("README-AR.txt", (root / "README-AR.txt").is_file()),
        ("VERSION.txt", (root / "VERSION.txt").is_file()),
        # فحص البصمة أداة العميل نفسها: بلا هذه الملفات لا يستطيع التأكد أن
        # الحزمة لم تتغيّر بعد المورّد، ولا يوجد توقيع رقمي بديل.
        ("Check-Package.cmd", (root / "Check-Package.cmd").is_file()),
        ("Check-Package.ps1", (root / "Check-Package.ps1").is_file()),
        (FINGERPRINT_NAME, (root / FINGERPRINT_NAME).is_file()),
        # إلغاء التثبيت: بدونه يبقى العميل بلا طريق لإزالة البرنامج، وتبقى مهمة
        # النسخ وقاعدة الجدار معلّقة على شيء غير موجود.
        ("Uninstall-Admrail.cmd", (root / "Uninstall-Admrail.cmd").is_file()),
        ("uninstall-admrail.ps1", (root / "uninstall-admrail.ps1").is_file()),
    ]
    for label, ok in required:
        if not ok:
            problems.append(f"مفقود: {label}")
    if os.name == "nt":
        if not (root / "Start-Admrail.cmd").is_file() or not (root / "start-admrail.ps1").is_file():
            problems.append("مفقود: ملف التشغيل Start-Admrail.cmd / start-admrail.ps1")
    elif not (root / "start-erp.sh").is_file():
        problems.append("مفقود: ملف التشغيل start-erp.sh")

    index = root / "frontend" / "dist" / "index.html"
    if index.is_file():
        html = index.read_text(encoding="utf-8", errors="ignore")
        for asset in re.findall(r'(?:src|href)="(\.?/?assets/[^"]+)"', html):
            relative = asset.lstrip("./")
            if not (root / "frontend" / "dist" / relative).is_file():
                problems.append(f"الواجهة تشير إلى أصل غير موجود: {asset}")
    return problems


def license_status(license_file: Path, *, machine_id: str = "") -> tuple[bool, str]:
    """فحص الترخيص بكود الخلفية نفسه (نفس المفتاح العام المترجم في الحزمة)."""
    sys.path.insert(0, str(BACKEND_SRC))
    from core import licensing  # noqa: PLC0415

    try:
        license_ = licensing.load_license_file(license_file, machine_id=machine_id)
    except licensing.LicenseError as exc:
        return False, str(exc)
    days = license_.days_left(date.today())
    suffix = f" — متبقٍ {days} يومًا" if days is not None else ""
    return True, f"{license_.summary_ar()}{suffix}"


def package_env(root: Path) -> dict[str, str]:
    """بيئة التشغيل كما يضبطها ملف التشغيل: مسارات الحزمة + .env."""
    env = dict(os.environ)
    env.update(read_env(root / ".env"))
    env.update(
        {
            "ENV_FILE": str(root / ".env"),
            "FRONTEND_DIST": str(root / "frontend" / "dist"),
            "ERP_STATIC_ROOT": str(root / "static"),
            "ERP_MEDIA_ROOT": str(root / "media"),
            "BACKUP_DIR": str(root / "backups"),
            "ERP_LICENSE_FILE": str(root / "license" / "license.json"),
            "DJANGO_SETTINGS_MODULE": "erp_v3.settings",
        }
    )
    return env


def _run(cmd: list[str], root: Path, env: dict[str, str]) -> tuple[int, str]:
    result = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def _http_get(url: str, opener=None, timeout: float = 5.0):
    request = urllib.request.Request(url, headers={"Accept": "*/*"})
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    return open_fn(request, timeout=timeout)


def smoke(root: Path, *, port: int, database_url: str = "", skip_login: bool = False) -> list[str]:
    """تشغيل فعلي للحزمة على قاعدة تجريبية. يرجع قائمة المشكلات (فارغة = نجاح)."""
    problems: list[str] = []
    env = package_env(root)
    if database_url:
        env["DATABASE_URL"] = database_url
    exe = str(exe_path(root))

    steps = [
        ("فحص الترخيص", [exe, "license_check"]),
        ("فحص الإعدادات", [exe, "check"]),
        ("migrate", [exe, "migrate", "--noinput"]),
        ("migrate --check", [exe, "migrate", "--check"]),
        ("collectstatic", [exe, "collectstatic", "--noinput"]),
    ]
    for label, cmd in steps:
        code, output = _run(cmd, root, env)
        print(f"  {'PASS' if code == 0 else 'FAIL'} — {label}")
        if code != 0:
            problems.append(f"{label}: {output.strip()[-800:]}")
            return problems

    smoke_user = "smoke_check"
    smoke_password = "SmokeCheck!2026"
    if not skip_login:
        # الحزمة لازم تشحن أمر إنشاء مدير الشركة: لو غاب، المثبّت بيفشل عند العميل.
        code, output = _run([exe, "create_company_admin", "--help"], root, env)
        print(f"  {'PASS' if code == 0 else 'FAIL'} — أمر إنشاء مدير الشركة مشحون في الحزمة")
        if code != 0:
            problems.append(f"create_company_admin --help: {output.strip()[-800:]}")
            return problems

        password_file = Path(tempfile.mkdtemp(prefix="admrail-smoke-")) / "smoke-admin.txt"
        password_file.write_text(smoke_password + "\n", encoding="utf-8")
        code, output = _run(
            [
                exe,
                "create_company_admin",
                "--company-name",
                "Smoke Verify Co",
                "--admin-username",
                smoke_user,
                "--admin-email",
                "smoke@example.invalid",
                "--admin-password-file",
                str(password_file),
            ],
            root,
            env,
        )
        # التشغيل الثاني على نفس القاعدة يجد شركة — هذه ليست مشكلة بحد ذاتها.
        already = "توجد شركة" in output or "موجود بالفعل" in output
        print(f"  {'PASS' if code == 0 or already else 'FAIL'} — إنشاء شركة ومديرها التجاريين")
        if code != 0 and not already:
            problems.append(f"create_company_admin: {output.strip()[-800:]}")

    log_dir = root / "logs"
    log_dir.mkdir(exist_ok=True)
    server_log = log_dir / "smoke-server.log"
    if os.name == "nt":
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(root / "start-admrail.ps1"),
            "-NoBrowser",
        ]
    else:
        cmd = ["bash", str(root / "start-erp.sh"), "--no-browser"]
    with server_log.open("w", encoding="utf-8") as log_handle:
        process = subprocess.Popen(
            cmd,
            cwd=str(root),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=(os.name != "nt"),
        )
    # ملف التشغيل يقرأ PORT من .env ويغلب أي قيمة خارجية، فنفحص المنفذ الفعلي.
    effective_port = int(str(env.get("PORT") or port).strip() or port)
    try:
        base = f"http://127.0.0.1:{effective_port}"
        ready = False
        for _ in range(60):
            if process.poll() is not None:
                break
            try:
                with _http_get(base + "/") as response:
                    ready = response.status == 200 and b'<div id="root"' in response.read(4096)
                if ready:
                    break
            except (urllib.error.URLError, OSError):
                time.sleep(1)
        print(f"  {'PASS' if ready else 'FAIL'} — الواجهة ترد على {base}/")
        if not ready:
            problems.append("الخادم لم يرد بالواجهة — انظر logs/smoke-server.log")
            return problems

        try:
            with _http_get(base + "/static/admin/css/base.css") as response:
                css_ok = response.status == 200 and response.read(64)
        except (urllib.error.URLError, OSError):
            css_ok = False
        print(f"  {'PASS' if css_ok else 'FAIL'} — أصول لوحة الإدارة (collectstatic)")
        if not css_ok:
            problems.append("ملفات static للوحة الإدارة لا تُخدم")

        try:
            with _http_get(base + "/api/modules/activities/") as response:
                api_ok = response.status == 200
        except urllib.error.HTTPError as exc:
            api_ok = exc.code in (401, 403)
        except (urllib.error.URLError, OSError):
            api_ok = False
        print(f"  {'PASS' if api_ok else 'FAIL'} — مسار الـAPI يرد (200 أو 401)")
        if not api_ok:
            problems.append("مسار الـAPI لا يرد")

        if not skip_login:
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            payload = json.dumps({"username": smoke_user, "password": smoke_password}).encode("utf-8")
            request = urllib.request.Request(
                base + "/api/auth/login/", data=payload, headers={"Content-Type": "application/json"}
            )
            login_ok = False
            token = ""
            mfa_challenge = False
            try:
                with opener.open(request, timeout=15) as response:
                    login_ok = response.status == 200
                    body = json.loads(response.read().decode("utf-8") or "{}")
                    token = str(body.get("token") or "")
                    # تحدي MFA يعني حساب مشرف عام أو مسجّل بجهاز، ولا يثبت أن
                    # مدير الشركة يدخل بكلمة السر. أي تحدي = فشل.
                    mfa_challenge = bool(body.get("mfa_enrollment_required") or body.get("mfa_required"))
            except urllib.error.HTTPError as exc:
                print(f"    دخول مرفوض: {exc.code} {exc.read()[:200]!r}")
            session_cookie = next((cookie for cookie in jar if cookie.name == "sessionid"), None)
            secure_flag = bool(session_cookie and session_cookie.secure)
            entered = login_ok and not mfa_challenge and (bool(token) or session_cookie is not None)
            print(f"  {'PASS' if entered else 'FAIL'} — الدخول بحساب المدير أعاد جلسة فعلية")
            if not entered:
                problems.append(
                    "تسجيل الدخول بحساب المدير لم يُقبل أو أعاد تحدي MFA بدل جلسة (قاعدة التجربة لازم تكون فاضية)"
                )
            if secure_flag:
                problems.append("كوكي الجلسة يحمل Secure على HTTP — المتصفح سيرفضه")
            print(f"  {'PASS' if not secure_flag else 'FAIL'} — كوكي الجلسة يصلح لـHTTP (بلا Secure)")
        return problems
    finally:
        if process.poll() is None:
            try:
                if os.name == "nt":
                    process.terminate()
                else:
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
            except OSError:
                process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="قائمة تحقق حزمة العميل: سورس، أسرار، هيكل، ترخيص، تشغيل.")
    ap.add_argument("--dir", required=True, help="مجلد الحزمة المجمّعة")
    ap.add_argument("--license", default="", help="مسار الترخيص (افتراضيًا <dir>/license/license.json)")
    ap.add_argument("--smoke", action="store_true", help="تشغيل فعلي على قاعدة تجريبية (لا تستخدم قاعدة عميل)")
    ap.add_argument("--database-url", default="", help="DATABASE_URL لقاعدة تجريبية (لـ--smoke)")
    ap.add_argument("--port", type=int, default=8123)
    ap.add_argument("--skip-login", action="store_true", help="تخطي اختبار تسجيل الدخول")
    ap.add_argument("--write-fingerprint", action="store_true", help="كتابة/تحديث بصمة الحزمة ثم الخروج")
    ap.add_argument("--check-fingerprint", action="store_true", help="فحص الحزمة مقابل بصمتها فقط")
    ap.add_argument(
        "--allow-env",
        action="store_true",
        help="اسمح بوجود .env داخل الحزمة — لبناء جهاز المالك وحده، لا للتسليم.",
    )
    opts = ap.parse_args(argv)

    root = Path(opts.dir).expanduser().resolve()
    if not root.is_dir():
        raise SystemExit(f"مجلد غير موجود: {root}")
    if opts.write_fingerprint:
        target = write_fingerprint(root)
        count = len(read_fingerprint(root))
        print(f"كُتبت البصمة: {target} ({count} ملفًا)")
        return 0
    if opts.check_fingerprint:
        if not read_fingerprint(root):
            print(f"لا بصمة في الحزمة ({FINGERPRINT_NAME}) — لا شيء لفحصه")
            return 2
        problems = check_fingerprint(root)
        for problem in problems:
            print(f"    {problem}")
        print("النتيجة: الحزمة مطابقة لبصمتها" if not problems else f"النتيجة: فشل — {len(problems)} اختلافًا")
        return 0 if not problems else 1

    failures: list[str] = []

    def report(label: str, problems: list[str]) -> None:
        print(f"{'PASS' if not problems else 'FAIL'} — {label}")
        for problem in problems:
            print(f"    {problem}")
        failures.extend(problems)

    report("الهيكل المطلوب", check_structure(root))
    report("لا سورس ولا خرائط سورس", scan_forbidden(root))
    report("لا أسرار داخل الحزمة", scan_secrets(root))
    report("إعدادات الحزمة بلا أسرار (client.json)", check_client_config(root))
    report("ترميز السكربتات يفتح على ويندوز", check_script_encoding(root))
    if read_fingerprint(root):
        report("الحزمة مطابقة لبصمتها", check_fingerprint(root))
    else:
        print(f"تحذير — لا بصمة في الحزمة ({FINGERPRINT_NAME}): شغّل --write-fingerprint عند البناء")

    env_file = root / ".env"
    if env_file.is_file() and opts.allow_env:
        report("إعدادات .env صالحة للعميل", check_env(read_env(env_file)))
    elif env_file.is_file():
        # الحزمة تُسلَّم بلا .env: الملف يحمل مفاتيح تشفير الحقول والنسخ،
        # وتسليمه يعني مشاركة مفاتيح جهاز المالك مع كل عميل، ومسح مفاتيح
        # العميل عند فك ZIP فوق تثبيت قائم.
        report(
            "الحزمة بلا .env (المثبّت يكتبه عند العميل)",
            [
                "الحزمة تحوي .env — لا تُسلَّم هكذا: احذفه، أو أعد البناء بلا --with-env. "
                "(لبناء جهاز المالك وحده: --allow-env)"
            ],
        )
    else:
        print("PASS — الحزمة بلا .env (Install-Admrail.cmd يكتبه على جهاز العميل بمفاتيح عشوائية)")

    license_file = Path(opts.license).expanduser() if opts.license else root / "license" / "license.json"
    if license_file.is_file():
        ok, message = license_status(license_file)
        report(f"الترخيص: {message}", [] if ok else [message])
    else:
        # الغياب لا يمنع التشغيل: البرنامج يفتح بوضع القراءة فقط، وبيانات
        # العميل مقروءة ومنسوخة. تحذير لا فشل (كان العكس).
        print("تحذير — الحزمة بلا ملف ترخيص: سيفتح البرنامج بوضع القراءة فقط حتى يُركَّب الترخيص")

    backend_dir = root / "backend"
    if backend_dir.is_dir():
        pyc = sum(1 for path in backend_dir.rglob("*.pyc"))
        readable = [p for p in backend_dir.rglob("*") if p.is_file() and p.suffix.lower() in FORBIDDEN_EXT]
        print(f"معلومة — ملفات .pyc في الخلفية: {pyc} (مكتبات طرف ثالث فقط؛ .pyc قابل للتفكيك)")
        print(f"معلومة — ملفات سورس مقروءة في الخلفية: {len(readable)}")

    if opts.smoke:
        print("تشغيل فعلي (--smoke) على قاعدة تجريبية…")
        report("تشغيل الحزمة", smoke(root, port=opts.port, database_url=opts.database_url, skip_login=opts.skip_login))

    if failures:
        print(f"\nالنتيجة: فشل — {len(failures)} مشكلة")
        return 1
    print("\nالنتيجة: نجاح")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
