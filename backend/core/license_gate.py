"""بوابة الترخيص داخل التطبيق: كل طلب HTTP يُفحص قبل أن يصل إلى أي شاشة.

في حزمة العميل يُفحص الترخيص في ملف التشغيل (`license_check`) قبل تشغيل
الخادم. هذه البوابة طبقة ثانية داخل البرنامج نفسه: لو شُغّل الخادم بطريق
آخر — أمر يدوي، خدمة، Docker، أو ملف تشغيل عُدّل — فكل طلب يُرد بخطأ 503
برسالة عربية واضحة، فلا تصل الشاشات ولا البيانات.

**قرار أحمد (١٧ ديسمبر ٢٠٢٦): بيانات العميل لا تُحبس مقابل فلوس.**
لذلك الترخيص المنتهي أو المفقود لا يرفض كل شيء: يتحوّل البرنامج إلى **وضع
القراءة فقط**:

  * القراءة مسموحة: كل شاشات العرض والتقارير.
  * الكتابة مقفولة: أي إنشاء أو تعديل أو حذف يُردّ ٤٠٣ برسالة عربية تشرح
    السبب، وكود `license_read_only`.
  * النسخ الاحتياطي والاسترجاع والتصدير وتركيب ترخيص جديد والدخول مسموحة
    دائمًا، فبيانات العميل تخرج معه في أي حال.
  * الترخيص التالف أو الموقّع بمفتاح آخر أو المرتبط بجهاز آخر ليس «انتهاءً»:
    يبقى رفضًا كاملًا (٥٠٣)، لأنه عبث أو ملف من جهاز آخر لا انتهاء صلاحية.

ما لا تتأثر به البوابة (مقصود):
  * أوامر الإدارة: `migrate` و`collectstatic` و`license_check` وغيرها تعمل
    قبل الخادم ولا تمر على الطلبات، فتبقى كما هي حتى يُرخّص النظام.
  * التطوير: `DEBUG=true` يتخطى الفحص — لا ترخيص على جهاز المطوّر.
  * الاختبارات: `manage.py test` يتخطاه (`settings.TESTING` أو `sys.argv`)،
    وإلا رُفض كل طلب في اختبارات المشروع القائمة كلها.
  * مفتاح إيقاف صريح: `LICENSE_ENFORCEMENT=off` لتشخيص أو بيئة بلا ترخيص.

الكاش: نتيجة الفحص تُحفظ في الذاكرة بعمر `LICENSE_CACHE_SECONDS` (افتراضيًا
60 ثانية)، ومفتاحها مسار الملف وزمن تعديله وحجمه — فلا قراءة ملف ولا تحقق
توقيع على كل طلب، ويُلتقط ملف الترخيص الجديد فور استبداله.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from html import escape
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone

from . import license_key, licensing

_logger = logging.getLogger("erp.licensing")

DEFAULT_CACHE_SECONDS = 60

# أسباب تعني «الترخيص انتهى أو لم يُركَّب» — وضع القراءة فقط.
READ_ONLY_REASONS = frozenset({"expired", "missing"})

# مسارات تعمل بكل الطرق في وضع القراءة فقط: النسخ والاسترجاع والتصدير
# (بيانات العميل تخرج معه)، تركيب ترخيص جديد، والدخول.
_ALWAYS_ALLOWED_PREFIXES = (
    "/api/backup/",
    "/api/setup/",
    "/api/auth/",
)

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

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
    }
)

_CACHE: dict[str, object] = {"key": None, "checked_at": 0.0, "status": None}

_REJECT_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>الترخيص غير سارٍ — Admrail ERP</title>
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
  <h1>البرنامج غير مرخّص</h1>
  <p>{message}</p>
  <p class="hint">لتفعيل البرنامج: ضع ملف license.json السليم في مجلد license بجوار ملف التشغيل،
     ثم أعد تشغيل البرنامج. وإن كان الترخيص منتهيًا فراجع المورّد لتجديده.</p>
  <p class="code">رمز الحالة: {reason}</p>
</main>
</body>
</html>
"""


def skip_reason() -> str:
    """سبب تخطي البوابة، أو نص فارغ إن كان الفحص واجبًا في هذا التشغيل."""
    if not bool(getattr(settings, "LICENSE_ENFORCEMENT", True)):
        return "disabled"
    if bool(getattr(settings, "DEBUG", False)):
        return "debug"
    if bool(getattr(settings, "TESTING", False)) or "test" in sys.argv:
        return "testing"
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
    """معرّف الجهاز الذي يقارنه ترخيص مرتبط بجهاز (فارغ = ترخيص غير مرتبط)."""
    return (os.environ.get("ERP_MACHINE_ID") or getattr(settings, "LICENSE_MACHINE_ID", "") or "").strip()


def _stamp(path: Path) -> tuple | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _status(ok: bool, reason: str, message: str, license_=None) -> dict:
    return {
        "ok": ok,
        "reason": reason,
        "message": message,
        "read_only": (not ok) and reason in READ_ONLY_REASONS,
        "customer": getattr(license_, "customer", ""),
        "expires": license_.expires.isoformat() if getattr(license_, "expires", None) else "",
    }


def _failure_reason(license_) -> str:
    """سبب الرفض الأدق لترخيص سليم التوقيع: منتهٍ أو لجهاز آخر."""
    expires = getattr(license_, "expires", None)
    if expires is not None and timezone.localdate() > expires:
        return "expired"
    if getattr(license_, "machine", ""):
        return "machine"
    return "invalid"


def _evaluate(path: Path) -> dict:
    if not path.is_file():
        return _status(False, "missing", "ملف الترخيص غير موجود — هذه نسخة غير مرخّصة.")
    try:
        raw = path.read_bytes()
    except OSError:
        return _status(False, "unreadable", "تعذّر قراءة ملف الترخيص — تحقق من وجود الملف وصلاحياته.")
    public_key_pem = license_key.PUBLIC_KEY_PEM
    try:
        license_ = licensing.parse_license(raw, public_key_pem=public_key_pem)
    except licensing.LicenseError as exc:
        return _status(False, "invalid", str(exc))
    try:
        licensing.check_license(raw, public_key_pem=public_key_pem, machine_id=machine_id())
    except licensing.LicenseError as exc:
        return _status(False, _failure_reason(license_), str(exc), license_)
    return _status(True, "ok", f"الترخيص سارٍ — {license_.summary_ar()}", license_)


def license_status(*, force: bool = False) -> dict:
    """حالة الترخيص الحالية، من الكاش ما دام ساريًا وملفه لم يتغيّر."""
    path = license_file_path()
    ttl = int(getattr(settings, "LICENSE_CACHE_SECONDS", DEFAULT_CACHE_SECONDS) or 0)
    now = time.monotonic()
    key = (str(path), _stamp(path), license_key.PUBLIC_KEY_PEM, machine_id())
    cached = _CACHE["status"]
    if not force and cached is not None and _CACHE["key"] == key and (now - float(_CACHE["checked_at"])) < ttl:
        return cached
    status = _evaluate(path)
    _CACHE["key"], _CACHE["checked_at"], _CACHE["status"] = key, now, status
    if not status["ok"]:
        _logger.warning("licensing: الطلب مرفوض — %s [%s]", status["message"], status["reason"])
    return status


def reset_cache() -> None:
    """إفراغ الكاش — للاختبارات، أو بعد تركيب ترخيص جديد في نفس العملية."""
    _CACHE["key"], _CACHE["checked_at"], _CACHE["status"] = None, 0.0, None


def _wants_json(request: HttpRequest) -> bool:
    """مسار API أو عميل يطلب JSON صريحًا: الرد بيانات، لا صفحة HTML."""
    if request.path.startswith("/api/"):
        return True
    accept = request.headers.get("Accept", "")
    return "application/json" in accept and "text/html" not in accept


def read_only_allows(method: str, path: str) -> bool:
    """هل يمرّ هذا الطلب في وضع القراءة فقط؟

    القراءة تمرّ دائمًا، وكذلك مسارات النسخ والاسترجاع والتصدير وتركيب
    الترخيص والدخول. أي كتابة على مسار آخر تُرفض.
    """
    if any(path.startswith(prefix) for prefix in _ALWAYS_ALLOWED_PREFIXES):
        return True
    return method.upper() in _READ_METHODS


def read_only_response(request: HttpRequest, status: dict) -> HttpResponse:
    """رد الكتابة في وضع القراءة فقط: ٤٠٣ وكود صريح، لا ٥٠٣ لكل شيء."""
    message = (
        "الترخيص غير سارٍ — البرنامج في وضع القراءة فقط: العرض والتقارير والنسخ "
        "الاحتياطي والاسترجاع والتصدير تعمل، والكتابة موقوفة حتى يُجدَّد الترخيص. "
        "ركّب الترخيص الجديد من شاشة الترخيص أو من الأداة."
    )
    if _wants_json(request):
        response = JsonResponse(
            {"detail": message, "code": "license_read_only", "reason": status["reason"]},
            status=403,
            json_dumps_params={"ensure_ascii": False},
        )
    else:
        page = _REJECT_PAGE.format(message=escape(message), reason=escape(status["reason"]))
        response = HttpResponse(page, status=403, content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-store"
    return response


def rejection_response(request: HttpRequest, status: dict) -> HttpResponse:
    """رد الرفض: 503 برسالة عربية — JSON لمسارات الـAPI وصفحة بسيطة للمتصفح."""
    if _wants_json(request):
        response = JsonResponse(
            {"detail": status["message"], "code": "license_invalid", "reason": status["reason"]},
            status=503,
            json_dumps_params={"ensure_ascii": False},
        )
    else:
        page = _REJECT_PAGE.format(message=escape(status["message"]), reason=escape(status["reason"]))
        response = HttpResponse(page, status=503, content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-store"
    return response


class LicenseGateMiddleware:
    """يرفض كل طلب ما دام الترخيص غير سارٍ، ويترك الطلب يمضي إن كان سليمًا."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest):
        if not skip_reason():
            try:
                status = license_status()
            except Exception:  # noqa: BLE001 — أي خلل غير متوقع في الفحص يرفض لا يمرر
                _logger.exception("licensing: تعذّر فحص الترخيص — الطلب مرفوض احتياطًا")
                status = _status(False, "error", "تعذّر التحقق من الترخيص — راجع المورّد.")
            if not status["ok"]:
                if status.get("read_only") and read_only_allows(request.method, request.path):
                    return self.get_response(request)
                if status.get("read_only"):
                    return read_only_response(request, status)
                return rejection_response(request, status)
        return self.get_response(request)
