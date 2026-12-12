"""بوابة الترخيص: تحسب الحالة مرة واحدة، وتُستخدم من WSGI وASGI والوسيط.

القرار المقصود: الترخيص يُفرض عند تشغيل الخدمة (wsgi/asgi) لا عند الاستيراد
العام، حتى تبقى أوامر مثل `migrate` و`collectstatic` والاختبارات تعمل — فبناء
الصور في CI لا يحتاج ترخيصًا، والتثبيت الجديد يمكن ترخيصه قبل تشغيله.

ترتيب الفحص: التوقيع ← بصمة الجهاز ← رجوع ساعة الجهاز ← انتهاء المدة.
رجوع الساعة قبل الانتهاء عن قصد: من لفّ الساعة للخلف يريد أن يبدو الترخيص
ساريًا، فيجب أن يُكشف قبل أن تُقرأ صلاحيته.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from . import checkpoint, public_key
from .fingerprint import collect_parts
from .verify import LicenseError, evaluate, verify_document

_logger = logging.getLogger("erp.licensing")

# أوامر تعمل بلا ترخيص: الاختبارات، بناء الصور، إدارة الترخيص نفسها، والهجرات
# (حتى يبقى إنقاذ النظام واستخراج البيانات ممكنًا لو انتهى الترخيص).
_SKIP_COMMANDS = frozenset(
    {
        "test",
        "collectstatic",
        "migrate",
        "makemigrations",
        "showmigrations",
        "license_fingerprint",
        "license_install",
        "license_status",
        "shell",
        "dbshell",
    }
)

_CACHE: dict = {"key": None, "status": None}


def skip_enforcement() -> bool:
    """هل هذا التشغيل من الأوامر المستثناة (اختبارات/بناء/إدارة الترخيص)؟"""
    return any(str(arg) in _SKIP_COMMANDS for arg in sys.argv[1:])


def license_file_path() -> Path:
    configured = str(getattr(settings, "LICENSE_FILE", "") or "").strip()
    return Path(configured) if configured else Path(settings.BASE_DIR) / "license" / "license.lic"


def public_key_b64() -> str:
    return str(getattr(settings, "LICENSE_PUBLIC_KEY", "") or public_key.PUBLIC_KEY_B64 or "").strip()


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _result(*, ok: bool, reason: str, message: str, witnesses: list, **extra) -> dict:
    result = {
        "ok": ok,
        "reason": reason,
        "message": message,
        "days_left": 0,
        "customer": "",
        "expires_on": "",
        "matched": 0,
        "required": 0,
        "warning": "",
        "witnesses": [witness.as_dict() for witness in witnesses],
    }
    result.update(extra)
    return result


def status(force: bool = False) -> dict:
    """حالة الترخيص الحالية (مع كاش قصير مفتاحه مسار الملف وزمن تعديله)."""
    path = license_file_path()
    key = (str(path), _mtime(path), public_key_b64(), str(getattr(settings, "BACKUP_DIR", "")))
    if not force and _CACHE["key"] == key and _CACHE["status"] is not None:
        return _CACHE["status"]
    result = _compute(path)
    _CACHE["key"], _CACHE["status"] = key, result
    return result


def _compute(path: Path) -> dict:
    now = timezone.now()
    witnesses = checkpoint.gather()

    if not path.exists():
        return _result(
            ok=False, reason="missing", message="ملف الترخيص غير موجود — هذه نسخة غير مرخّصة.", witnesses=witnesses
        )
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _result(ok=False, reason="unreadable", message="ملف الترخيص غير مقروء أو تالف.", witnesses=witnesses)
    try:
        info = verify_document(document, public_key_b64())
    except LicenseError as exc:
        return _result(ok=False, reason="invalid", message=str(exc), witnesses=witnesses)

    current_parts = collect_parts()
    verdict = evaluate(info, today=now.date(), current_parts=current_parts)
    offender = checkpoint.evaluate(witnesses, now)
    common = {
        "customer": info.customer,
        "expires_on": info.expires_on.isoformat(),
        "matched": verdict.matched,
        "required": verdict.required,
        "features": list(info.features),
        "max_users": info.max_users,
        "max_branches": info.max_branches,
    }

    if offender is not None:
        stamp = offender.moment.strftime("%Y-%m-%d %H:%M") if offender.moment else "—"
        return _result(
            ok=False,
            reason="clock",
            message=f"ساعة الجهاز رجعت للخلف: آخر دليل على الوقت الحقيقي هو {stamp} UTC ({offender.detail}).",
            witnesses=witnesses,
            **common,
        )
    if not verdict.fingerprint_ok:
        return _result(
            ok=False,
            reason="fingerprint",
            message="الترخيص صادر لجهاز آخر — بصمة هذا الجهاز لا تطابق الترخيص.",
            witnesses=witnesses,
            **common,
        )
    if verdict.expired:
        return _result(
            ok=False,
            reason="expired",
            message=f"انتهت صلاحية الترخيص في {info.expires_on.isoformat()}.",
            witnesses=witnesses,
            **common,
        )

    checkpoint.record(now)
    return _result(
        ok=True,
        reason="ok",
        message="الترخيص سارٍ.",
        witnesses=witnesses,
        days_left=verdict.days_left,
        warning=verdict.warning,
        **common,
    )


def assert_licensed() -> None:
    """يرفع خطأً واضحًا فيوقف تشغيل الخدمة عندما لا يكون الترخيص ساريًا."""
    if skip_enforcement():
        return
    current = status()
    if current["ok"]:
        if current.get("warning"):
            _logger.warning("licensing: %s", current["warning"])
        return
    message = f"{current['message']} [{current['reason']}]"
    _logger.error("licensing: %s", message)
    print(f"ERP-v3: {message}", file=sys.stderr)
    raise ImproperlyConfigured(message)
