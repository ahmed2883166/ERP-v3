"""بوابة الترخيص داخل التطبيق: حالة الترخيص تُحسب مرة، وتُفرض على كل طلب.

في حزمة العميل يُفحص الترخيص في ملف التشغيل (`license_check`) قبل تشغيل
الخادم. هذه البوابة طبقة ثانية داخل البرنامج نفسه: لو شُغّل الخادم بطريق
آخر — أمر يدوي، خدمة، Docker، أو ملف تشغيل عُدّل — فالفحص نفسه يُطبَّق.

**قرار أحمد (١٧ ديسمبر ٢٠٢٦): بيانات العميل لا تُحبس مقابل فلوس.**
لذلك لا يوجد في هذه البوابة ردّ ٥٠٣ على كل شيء. الترخيص المنتهي أو الناقص أو
التالف يعني **وضع القراءة فقط**:

  * القراءة مسموحة: كل شاشات العرض والتقارير.
  * الكتابة مقفولة: أي إنشاء أو تعديل أو حذف يُردّ ٤٠٣ برسالة عربية تشرح
    السبب وتقول كيف يُجدَّد الترخيص.
  * **النسخ الاحتياطي والاسترجاع والتصدير مسموحة دائمًا** (`ALWAYS_ALLOWED`)،
    فبيانات العميل تخرج معه في أي حال — حتى لو لم يجدّد.
  * تركيب ترخيص جديد: باستبدال ملف الترخيص وإعادة التشغيل. مسار
    `/api/setup/` مسموح في وضع القراءة فقط لكنه لا يخدم التجديد بعد وجود
    شركة (`SetupView` يرد 403 حين توجد شركة) — يُستخدم في الإعداد الأول
    وبعد التصفير فقط.

ما لا تتأثر به البوابة (مقصود):
  * أوامر الإدارة: `migrate` و`collectstatic` و`license_check` وغيرها تعمل
    قبل الخادم ولا تمر على الطلبات.
  * الاختبارات: `manage.py test` يتخطاه (`settings.TESTING` أو `sys.argv`).
  * مفتاح إيقاف صريح: `LICENSE_ENFORCEMENT=off` (جهاز المالك، أو بيئة بلا
    ترخيص بقرار صريح) — **خارج حزمة العميل فقط**.
  * `DEBUG=true` **لم يبق مفتاح تخطي**: ملف `.env` ملك العميل، و`DEBUG` فيه
    كان يفتح البوابة له. التطوير عندنا يستخدم `LICENSE_ENFORCEMENT=off`
    صراحةً.
  * حزمة العميل (`ERP_CLIENT_PACKAGE=1`، يضبطه ملف التشغيل): البوابة واجبة
    دائمًا. لا `DEBUG` ولا `LICENSE_ENFORCEMENT` في `.env` يتخطاها.

ساعة الجهاز: تاريخ الانتهاء يُقارن بتاريخ الجهاز، وإرجاع التاريخ كان يمدّ
الترخيص بلا حد. لذلك يُحفظ «آخر يوم شوهد» بجوار ملف الترخيص، ويوم يسبق
المحفوظ بأكثر من `LICENSE_CLOCK_TOLERANCE_DAYS` يُعدّ عبثًا بساعة الجهاز
فيعمل البرنامج بوضع القراءة فقط.

الكاش: نتيجة الفحص تُحفظ في الذاكرة بعمر `LICENSE_CACHE_SECONDS` (افتراضيًا
60 ثانية، وبسقف `MAX_CACHE_SECONDS`)، ومفتاحها مسار الملف وزمن تعديله وحجمه —
فلا قراءة ملف ولا تحقق توقيع على كل طلب، ويُلتقط ملف الترخيص الجديد فور
استبداله.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from datetime import date, timedelta
from html import escape
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from core.clock import today as clock_today

from . import license_key, licensing

_logger = logging.getLogger("erp.licensing")

DEFAULT_CACHE_SECONDS = 60
# سقف عمر الكاش: كاش بلا سقف يُبقي ترخيصًا منتهيًا «سليمًا» في الذاكرة.
MAX_CACHE_SECONDS = 300
# تسامح إرجاع ساعة الجهاز: فروق صغيرة (توقيت صيفي، تصحيح يدوي) تُمرَّر،
# والإرجاع الكبير يعني محاولة تمديد الترخيص بتغيير الساعة.
CLOCK_TOLERANCE_DAYS = 3

# الطلبات التي لا تُغيّر بيانات: مسموحة في وضع القراءة فقط.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# مسارات تبقى مسموحة دائمًا حتى بترخيص منتهٍ أو ناقص — **بشكل صريح لكل مسار
# وطريقة**، لا بادئة عامة. البادئة العامة تفتح ما لا نقصده: `/api/backup/`
# كله يشمل التصفير (محو بيانات الشركة)، و`/api/auth/` كله يشمل تغيير البريد.
#
# ما هنا هو حق العميل في بياناته وحسابه: يخرج ببياناته (نسخة/استرجاع/تصدير)،
# ويدخل على حسابه، ويركّب ترخيصًا جديدًا. كل مسار في هذه القائمة يبقى محميًا
# بمصادقته وصلاحياته ونطاق شركته كما هو — البوابة تمرّر الطلب ولا تمنح شيئًا:
#   * `/api/auth/*` كلها تعمل على الحساب والجلسة، وكل واحدة منها تتحقق بنفسها
#     (CSRF للدخول، كلمة المرور الحالية، رمز الاستعادة، تحقق TOTP).
#   * `/api/backup/*` تحمل `IsAuthenticated` + `ModulePermission`
#     (`backup:manage`) + `SystemBackupAdmin`، ونسخة الشركة تُحدَّد من
#     `company_from_request` فلا تعبر حدود الشركة.
#   * التصدير يمرّ بصلاحيات الاستيراد/التصدير ونطاق الشركة نفسه.
#
# **غير مسموح صراحةً:** التصفير (`/api/backup/reset/*`)، وجداول النسخ
# (`/api/backup/schedules/`)، وأي كتابة على بيانات العمل.
_READ_ONLY_RULES: tuple[tuple[str, str], ...] = (
    # الحساب والجلسة (كلها بفحوصها الذاتية)
    ("POST", r"/api/auth/login/?"),
    ("POST", r"/api/auth/logout/?"),
    ("GET", r"/api/auth/csrf/?"),
    ("POST", r"/api/auth/session/?"),
    ("GET", r"/api/auth/me/?"),
    ("POST", r"/api/auth/change-password/?"),
    ("POST", r"/api/auth/forgot-password/?"),
    ("POST", r"/api/auth/reset-session/?"),
    ("POST", r"/api/auth/reset-password/?"),
    ("POST", r"/api/auth/mfa/setup/?"),
    ("POST", r"/api/auth/mfa/enable/?"),
    ("POST", r"/api/auth/mfa/verify/?"),
    ("POST", r"/api/auth/mfa/recovery/?"),
    ("GET", r"/api/auth/mfa/status/?"),
    ("POST", r"/api/auth/mfa/disable/?"),
    ("POST", r"/api/auth/mfa/recovery-codes/?"),
    # تركيب الترخيص (إعداد أول أو تجديد) — طريق الخروج من وضع القراءة فقط
    ("POST", r"/api/setup/?"),
    # النسخة الكاملة (مشرف النظام): الحالة والبدء والتنزيل والاسترجاع
    ("GET", r"/api/backup/status/?"),
    ("GET", r"/api/backup/settings/?"),
    ("PUT", r"/api/backup/settings/?"),
    ("GET", r"/api/backup/download/?"),
    ("GET", r"/api/backup/auto/[^/]+/?"),
    ("POST", r"/api/backup/restore/?"),
    ("POST", r"/api/backup/restore/confirm/?"),
    # نسخة شركة واحدة: إنشاء/عرض/تنزيل/استرجاع
    ("GET", r"/api/backup/company-backups/?"),
    ("POST", r"/api/backup/company-backups/?"),
    ("GET", r"/api/backup/company-backups/\d+/download/?"),
    ("POST", r"/api/backup/company-backups/\d+/restore/?"),
    ("POST", r"/api/backup/company-backups/upload-restore/?"),
    # تصدير البيانات (Excel) — خروج بيانات العميل بلا كتابة
    ("GET", r"/api/import_export/entities/?"),
    ("GET", r"/api/import_export/template/?"),
    ("POST", r"/api/import_export/export/?"),
)

_READ_ONLY_COMPILED = tuple((method, re.compile(pattern)) for method, pattern in _READ_ONLY_RULES)

# مسارات مدمِّرة لا تُفتح في وضع القراءة فقط: التصفير يمحو بيانات الشركة،
# وليس نسخًا ولا استرجاعًا. الاسترجاع نفسه له مساره (`/api/backup/restore/`).
READ_ONLY_DENIED = (
    r"/api/backup/reset/request/?",
    r"/api/backup/reset/confirm/?",
)

# أوامر تُشغّل قبل الخادم ولا تخدم طلبات: البوابة تتخطاها احتياطًا لو نادى
# أحدهم الحالة من داخل أمر إداري (لا طلبات فيه أصلًا، لكن لا كسر ولا مفاجأة).
_SKIP_COMMANDS = frozenset(
    {
        "test",
        "migrate",
        "makemigrations",
        "showmigrations",
        "collectstatic",
        "createsuperuser",
        "shell",
        "dbshell",
        "license_check",
        # يفحص كلمة سر المدير وقت التثبيت، قبل وجود ترخيص على الجهاز.
        "check_password",
        # ينشئ الشركة ومديرها ويثبّت الترخيص بنفسه — لا يمرّ على بوابة الطلبات.
        "create_company_admin",
    }
)

_CACHE: dict[str, object] = {"key": None, "checked_at": 0.0, "status": None}

_REJECT_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>البرنامج في وضع القراءة فقط — Admrail ERP</title>
<style>
  html, body {{ margin: 0; padding: 0; background: #f4f5f7; }}
  body {{
    font-family: "Segoe UI", Tahoma, Arial, sans-serif;
    color: #1f2933;
    display: flex;
    min-height: 100vh;
    align-items: center;
    justify-content: center;
  }}
  main {{
    background: #fff;
    border: 1px solid #d9dee5;
    border-radius: 10px;
    box-shadow: 0 2px 10px rgba(31, 41, 51, 0.08);
    max-width: 620px;
    padding: 32px 36px;
    line-height: 1.9;
  }}
  h1 {{ font-size: 22px; margin: 0 0 16px; color: #b42318; }}
  p {{ margin: 0 0 12px; font-size: 16px; }}
  .hint {{ color: #52606d; font-size: 15px; }}
  .code {{ color: #7b8794; font-size: 13px; margin: 0; }}
</style>
</head>
<body>
<main>
  <h1>البرنامج في وضع القراءة فقط</h1>
  <p>{message}</p>
  <p class="hint">بياناتك كلها موجودة ومقروءة، والنسخ الاحتياطي والاسترجاع يعملان الآن.
     لتشغيل الحفظ من جديد: ضع ملف الترخيص السليم في مجلد license بجوار ملف التشغيل،
     أو أدخل مفتاح الترخيص من شاشة الإعداد، ثم أعد تشغيل البرنامج.</p>
  <p class="code">رمز الحالة: {reason_label}</p>
</main>
</body>
</html>
"""


def client_package() -> bool:
    """هل نعمل داخل حزمة عميل؟ علامة يضبطها ملف التشغيل `start-admrail.ps1`.

    في هذه الحالة البوابة واجبة بلا استثناء: `.env` ملك العميل، فأي مفتاح فيه
    (`DEBUG` أو `LICENSE_ENFORCEMENT`) لا يجوز أن يفتح التطبيق بلا ترخيص.
    """
    return os.environ.get("ERP_CLIENT_PACKAGE", "").strip().lower() in {"1", "true", "yes", "on"}


def skip_reason() -> str:
    """سبب تخطي البوابة، أو نص فارغ إن كان الفحص واجبًا في هذا التشغيل."""
    # الاختبارات أولًا: تحتاج تجاوزًا حتى داخل حزمة عميل (لا ترخيص في CI).
    if bool(getattr(settings, "TESTING", False)) or sys.argv[1:2] == ["test"]:
        return "testing"
    if client_package():
        return ""
    if not bool(getattr(settings, "LICENSE_ENFORCEMENT", True)):
        return "disabled"
    if any(arg in _SKIP_COMMANDS for arg in sys.argv[1:]):
        return "command"
    return ""


def license_file_path() -> Path:
    """مسار ملف الترخيص: `ERP_LICENSE_FILE` ثم إعداد `LICENSE_FILE` ثم المسار الافتراضي."""
    configured = (os.environ.get("ERP_LICENSE_FILE") or getattr(settings, "LICENSE_FILE", "") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(settings.BASE_DIR).parent / "license" / "license.json"


def machine_id() -> str:
    """معرّف الجهاز الذي يقارنه ترخيص مرتبط بجهاز (فارغ = ترخيص غير مرتبط).

    المصدر هو الجهاز نفسه (`core.machine_id`)، ومتغير البيئة يبقى تجاوزًا
    للاختبارات وأداة المالك. في حزمة عميل يُتجاهل المتغير تمامًا: نسخ الترخيص
    إلى جهاز آخر مع نسخ المتغير كان يمرّر ربط الجهاز.
    """
    from core import machine_id as machine_source  # noqa: PLC0415  (تفادي الاستيراد الدائري)

    if client_package():
        # حزمة عميل: الجهاز وحده، بلا متغير ولا إعداد. نسخ الترخيص إلى جهاز
        # آخر مع نسخ المتغير كان يمرّر ربط الجهاز.
        return machine_source.resolve_machine_id(allow_env=False)
    # خارجه (تطوير، CI، جهاز المالك): الإعداد الصريح أولًا — هو ما تتخطاه
    # الاختبارات وملفات تشغيل المالك، ولا معنى له في حزمة عميل.
    configured = (getattr(settings, "LICENSE_MACHINE_ID", "") or "").strip()
    if configured:
        return configured
    value = machine_source.resolve_machine_id()
    if value:
        return value
    return (os.environ.get("ERP_MACHINE_ID") or "").strip()


def _stamp(path: Path) -> tuple | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _status(ok: bool, reason: str, message: str, license_=None) -> dict:
    return {
        "ok": ok,
        "read_only": not ok,
        "reason": reason,
        "message": message,
        "customer": getattr(license_, "customer", ""),
        "expires": license_.expires.isoformat() if getattr(license_, "expires", None) else "",
    }


def clock_state_path(path: Path) -> Path:
    """ملف «آخر يوم شوهد» بجوار الترخيص — مرجع ضد إرجاع ساعة الجهاز."""
    return path.parent / ".license-clock.json"


def _clock_guard(path: Path, today: date) -> str:
    """يسجّل آخر يوم شوهد ويرفض إرجاع الساعة. يرجع رسالة عربية أو نصًا فارغًا."""
    state = clock_state_path(path)
    watermark: date | None = None
    try:
        stored = json.loads(state.read_text(encoding="utf-8"))
        watermark = date.fromisoformat(str(stored.get("last_seen", "")))
    except (OSError, ValueError, TypeError):
        watermark = None
    if watermark is not None and today < watermark - timedelta(days=CLOCK_TOLERANCE_DAYS):
        return (
            f"ساعة الجهاز متأخرة عن آخر تشغيل ({watermark.isoformat()}) — "
            "البرنامج يعمل بوضع القراءة فقط حتى تُصحَّح ساعة الجهاز."
        )
    if watermark is None or today > watermark:
        try:
            state.parent.mkdir(parents=True, exist_ok=True)
            temporary = state.with_name(state.name + ".tmp")
            temporary.write_text(json.dumps({"last_seen": today.isoformat()}, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, state)
        except OSError:
            # تعذّر التسجيل ليس سببًا لمنع العميل من بياناته.
            _logger.debug("licensing: تعذّر تسجيل آخر يوم شوهد في %s", state)
    return ""


def _evaluate(path: Path) -> dict:
    status = licensing.evaluate_file(
        path,
        public_key_pem=license_key.PUBLIC_KEY_PEM,
        # نفس اليوم الذي يقارنه حارس الساعة: توقيت النظام في Docker UTC
        # وساعة البرنامج Africa/Cairo، فكان الترخيص ينتهي/يبدأ يومًا مختلفًا
        # عن اليوم الذي يراقبه الحارس.
        today=clock_today(),
        machine_id=machine_id(),
    )
    clock = _clock_guard(path, clock_today())
    if not status.ok:
        return _status(False, status.reason, status.message, status.license)
    if clock:
        return _status(False, "clock", clock, status.license)
    return _status(True, "ok", status.message, status.license)


def license_status(*, force: bool = False) -> dict:
    """حالة الترخيص الحالية، من الكاش ما دام ساريًا وملفه لم يتغيّر."""
    path = license_file_path()
    configured = int(getattr(settings, "LICENSE_CACHE_SECONDS", DEFAULT_CACHE_SECONDS) or 0)
    ttl = max(0, min(configured, MAX_CACHE_SECONDS))
    now = time.monotonic()
    key = (str(path), _stamp(path), license_key.PUBLIC_KEY_PEM, machine_id())
    cached = _CACHE["status"]
    if not force and cached is not None and _CACHE["key"] == key and (now - float(_CACHE["checked_at"])) < ttl:
        return cached
    status = _evaluate(path)
    _CACHE["key"], _CACHE["checked_at"], _CACHE["status"] = key, now, status
    if not status["ok"]:
        _logger.warning("licensing: وضع القراءة فقط — %s [%s]", status["message"], status["reason"])
    return status


def reset_cache() -> None:
    """إفراغ الكاش — للاختبارات، أو بعد تركيب ترخيص جديد في نفس العملية."""
    _CACHE["key"], _CACHE["checked_at"], _CACHE["status"] = None, 0.0, None


RENEWAL_HINT = "راجع مزوّد البرنامج لتجديد الترخيص أو لتركيب ترخيص جديد."

# أسباب ليست «ترخيصًا غير سارٍ» بل **عطلًا في الفحص نفسه**: تعذّر التحقق من
# الترخيص، أو تعذّر قراءة ملفه. الخلط بينها وبين الترخيص المنتهي كان يجعل
# العميل يظن أن ترخيصه انتهى وهو عطل — أو يجدد ترخيصًا سليمًا بلا سبب.
FAULT_REASONS = frozenset({"error", "unreadable"})

_REASON_MESSAGES = {
    "expired": "انتهى الترخيص",
    "missing": "لا يوجد ترخيص على هذا الجهاز",
    "invalid": "الترخيص غير صالح",
    "signature": "توقيع الترخيص غير صحيح",
    "machine": "الترخيص مرتبط بجهاز آخر",
    "clock": "ساعة الجهاز عادت للخلف — فُرض وضع القراءة فقط",
    # بلا مسار ملف: الرسالة تصل إلى العميل، ومسار الترخيص على السيرفر
    # معلومة داخلية لا تُعرض.
    "unreadable": "تعذّر قراءة ملف الترخيص على هذا السيرفر",
    "error": "تعذّر التحقق من الترخيص بسبب عطل فني",
}

# تسمية عربية قصيرة لرمز الحالة تُعرض للعميل في صفحة الرفض: رمز خام مثل
# `missing` أو `clock` لا يقول للعميل شيئًا، وكان يظهر كما هو.
_REASON_LABELS = {
    "expired": "انتهى الترخيص",
    "missing": "لا يوجد ترخيص على هذا الجهاز",
    "invalid": "الترخيص غير صالح",
    "signature": "توقيع الترخيص غير صحيح",
    "machine": "الترخيص مرتبط بجهاز آخر",
    "clock": "ساعة الجهاز غير مضبوطة",
    "unreadable": "تعذّرت قراءة ملف الترخيص",
    "error": "عطل فني في فحص الترخيص",
}

FAULT_MESSAGE = (
    "تعذّر التحقق من الترخيص بسبب عطل فني في الخادم — هذا عطل، وليس رفضًا لصلاحية "
    "الترخيص. البرنامج يعمل بوضع القراءة فقط حتى يُصلَح العطل، والنسخ الاحتياطي "
    "والاسترجاع مسموحان."
)


def reason_code(status: dict) -> str:
    """كود الرد: «ترخيص غير سارٍ» أم «عطل أثناء فحصه» — لا خلط بينهما."""
    if status.get("ok"):
        return "ok"
    if status.get("reason") in FAULT_REASONS:
        return "license_check_unavailable"
    return "license_read_only"


def display_message(status: dict) -> str:
    """رسالة الرد للعميل: رسالة العطل صريحة، ورسالة الترخيص كما هي."""
    if status.get("reason") in FAULT_REASONS:
        return FAULT_MESSAGE
    return status.get("message") or _REASON_MESSAGES.get(status.get("reason"), "الترخيص غير سليم")


def status_payload(*, force: bool = False) -> dict:
    """حالة الترخيص بشكل جاهز للعرض: سبب مفهوم، وتاريخ، وأيام متبقية، ورسالة."""
    status = license_status(force=force)
    days_left = None
    expires = status.get("expires") or ""
    if expires:
        try:
            days_left = (date.fromisoformat(expires) - clock_today()).days
        except ValueError:
            days_left = None
    if status["ok"]:
        if days_left is not None and days_left <= 30:
            message = f"الترخيص ساري حتى {expires} — باقٍ {days_left} يومًا. {RENEWAL_HINT}"
        else:
            message = f"الترخيص ساري حتى {expires}." if expires else "الترخيص ساري."
    elif status["reason"] in FAULT_REASONS:
        # عطل أثناء الفحص ليس ترخيصًا منتهيًا: لا نصيحة تجديد هنا.
        message = FAULT_MESSAGE
    else:
        head = _REASON_MESSAGES.get(status["reason"], status.get("message") or "الترخيص غير سليم")
        if status["reason"] == "expired" and expires:
            head = f"انتهى الترخيص في {expires}"
        message = f"{head} — البرنامج في وضع القراءة فقط. {RENEWAL_HINT}"
    return {
        "ok": status["ok"],
        "read_only": status["read_only"],
        "reason": status["reason"],
        # التمييز الذي يطلبه العميل والمشغّل: ترخيص أم عطل.
        "code": reason_code(status),
        "fault": status["reason"] in FAULT_REASONS,
        "expires": expires,
        "days_left": days_left,
        "message": message,
        # بلا مسار ملف على القرص: البانر يعرض اسم العميل وحالة الترخيص فقط.
        # مسار الملف على جهاز العميل معلومة داخلية لا تُعرض لغير صاحب الجهاز.
        "renewal": {
            "how": "استبدل ملف الترخيص بملف جديد موقّع من المزوّد، ثم أعد تشغيل البرنامج.",
        },
    }


def status_view(request: HttpRequest) -> HttpResponse:
    """GET /api/license/status/ — للقراءة فقط، بلا مصادقة (البانر قبل الدخول)."""
    return JsonResponse(status_payload(), json_dumps_params={"ensure_ascii": False})


def read_only_allows(method: str, path: str) -> bool:
    """هل يمرّ هذا الطلب في وضع القراءة فقط؟

    القراءة تمرّ دائمًا. الكتابة تُرفض إلا على مسار وطريقة مذكورين صراحةً في
    `_READ_ONLY_RULES` (نسخ/استرجاع/تصدير/حساب/تركيب ترخيص) وبعد استبعاد
    المسارات المدمّرة. البوابة لا تمنح صلاحية: الطلب الممرَّر يمرّ بمصادقته
    وصلاحياته ونطاق شركته كما في أي وقت.
    """
    if (method or "").upper() in SAFE_METHODS:
        return True
    target = path or ""
    verb = (method or "").upper()
    if any(re.fullmatch(pattern, target) for pattern in READ_ONLY_DENIED):
        return False
    return any(verb == rule_method and pattern.fullmatch(target) for rule_method, pattern in _READ_ONLY_COMPILED)


def _wants_json(request: HttpRequest) -> bool:
    """مسار API أو عميل يطلب JSON صريحًا: الرد بيانات، لا صفحة HTML."""
    if request.path.startswith("/api/"):
        return True
    accept = request.headers.get("Accept", "")
    return "application/json" in accept and "text/html" not in accept


def read_only_response(request: HttpRequest, status: dict) -> HttpResponse:
    """ردّ منع الكتابة في وضع القراءة فقط: 403 برسالة عربية."""
    code = reason_code(status)
    message = display_message(status)
    if _wants_json(request):
        response = JsonResponse(
            {
                "detail": message,
                "code": code,
                "reason": status["reason"],
                "read_only": True,
            },
            status=403,
            json_dumps_params={"ensure_ascii": False},
        )
    else:
        page = _REJECT_PAGE.format(
            message=escape(message),
            reason_label=escape(_REASON_LABELS.get(status["reason"], "الترخيص غير سليم")),
        )
        response = HttpResponse(page, status=403, content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-store"
    response["X-License-Mode"] = "read-only"
    response["X-License-Reason"] = status["reason"]
    # الكود نفسه في الترويسة: الواجهة والمراقبة تقرآن الفرق بلا جسم الرد.
    response["X-License-Code"] = code
    return response


class LicenseGateMiddleware:
    """يحسب حالة الترخيص مرة لكل طلب: سليم = الطلب يمضي، وإلا قراءة فقط.

    في وضع القراءة فقط تُقفل الكتابة (٤٠٣) وتبقى القراءة والنسخ والاسترجاع
    والتصدير وتركيب الترخيص. لا يوجد ردّ يمنع العميل من الوصول إلى بياناته.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        if skip_reason():
            return self.get_response(request)
        try:
            status = license_status()
        except Exception:  # noqa: BLE001 — أي خلل غير متوقع في الفحص = قراءة فقط، لا حبس بيانات
            _logger.exception("licensing: تعذّر فحص الترخيص — البرنامج في وضع القراءة فقط")
            status = _status(
                False,
                "error",
                "تعذّر التحقق من الترخيص — البرنامج يعمل بوضع القراءة فقط، والنسخ الاحتياطي والاسترجاع مسموحان.",
            )
        request.license_status = status
        if status["ok"]:
            return self.get_response(request)
        if not read_only_allows(request.method, request.path):
            return read_only_response(request, status)
        response = self.get_response(request)
        # الترويسة تجعل الواجهة تعرض شريط «قراءة فقط» بلا مسار إضافي.
        response["X-License-Mode"] = "read-only"
        response["X-License-Reason"] = status["reason"]
        response["X-License-Code"] = reason_code(status)
        return response
