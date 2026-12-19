#!/usr/bin/env python
"""قائمة تحقق لحزمة العميل: لا سورس، لا أسرار، هيكل مكتمل، ترخيص سليم، وتشغيل فعلي.

يُستدعى من مكانين:
  * package_client.py — قبل إعلان نجاح التجميع (فحص السورس والأسرار).
  * يدويًا — على الحزمة المجمّعة قبل تسليمها للعميل:

        python build/package/verify_package.py --dir dist-client/AdmrailERP
        python build/package/verify_package.py --dir dist-client/AdmrailERP \\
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
}

TEXT_EXT = {".env", ".txt", ".json", ".html", ".js", ".css", ".md", ".yml", ".yaml", ".ini", ".cfg", ".csv"}
MAX_SCAN_BYTES = 2 * 1024 * 1024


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


def _is_text(path: Path) -> bool:
    if path.suffix.lower() in TEXT_EXT:
        return True
    return path.name in {".env", "README", "VERSION.txt"}


def scan_secrets(root: Path) -> list[str]:
    """فحص الملفات النصية عن مفاتيح وكلمات سر. الملفات التنفيذية لا تُفحص نصًّا."""
    problems: list[str] = []
    for path in _iter_files(root):
        if not _is_text(path) or path.stat().st_size > MAX_SCAN_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(text):
                problems.append(f"{label} في {path.relative_to(root)}")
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


def check_structure(root: Path) -> list[str]:
    problems: list[str] = []
    required = [
        ("backend/erp-backend(.exe)", exe_path(root).is_file()),
        ("frontend/dist/index.html", (root / "frontend" / "dist" / "index.html").is_file()),
        (".env", (root / ".env").is_file()),
        ("license/", (root / "license").is_dir()),
        ("backups/", (root / "backups").is_dir()),
        ("README-AR.txt", (root / "README-AR.txt").is_file()),
        ("VERSION.txt", (root / "VERSION.txt").is_file()),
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
    opts = ap.parse_args(argv)

    root = Path(opts.dir).expanduser().resolve()
    if not root.is_dir():
        raise SystemExit(f"مجلد غير موجود: {root}")
    failures: list[str] = []

    def report(label: str, problems: list[str]) -> None:
        print(f"{'PASS' if not problems else 'FAIL'} — {label}")
        for problem in problems:
            print(f"    {problem}")
        failures.extend(problems)

    report("الهيكل المطلوب", check_structure(root))
    report("لا سورس ولا خرائط سورس", scan_forbidden(root))
    report("لا أسرار نصية", scan_secrets(root))

    env_file = root / ".env"
    if env_file.is_file():
        report("إعدادات .env صالحة للعميل", check_env(read_env(env_file)))

    license_file = Path(opts.license).expanduser() if opts.license else root / "license" / "license.json"
    if license_file.is_file():
        ok, message = license_status(license_file)
        report(f"الترخيص: {message}", [] if ok else [message])
    else:
        report("ملف الترخيص موجود", [f"لا يوجد ملف ترخيص: {license_file}"])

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
