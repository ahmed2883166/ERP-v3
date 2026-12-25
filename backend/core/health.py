"""فحص صحة الخدمة: هل الخادم يخدم؟ وإن لم يخدم، أهو ترخيص أم عطل؟

الخلط الذي يمنعه هذا الملف: ردّ 503 واحد للسببين، فيظن العميل أن ترخيصه
انتهى وهو عطل، أو يجدد ترخيصًا سليمًا لأن الخادم متعب.

القاعدة:

  * الترخيص المنتهي أو الناقص أو غير الصالح: البرنامج **يخدم** — قراءة فقط
    (قرار أحمد ١٧ ديسمبر ٢٠٢٦: بيانات العميل لا تُحبس مقابل فلوس). ليس عطلًا
    ولا 503: الحالة `degraded` والكود `license_read_only`.
  * عطل أثناء فحص الترخيص أو تعذّر قراءة ملفه: الخادم لا يستطيع الحكم على
    حالته أصلًا، فليس «ترخيصًا غير سارٍ». 503 وكوده `license_check_unavailable`.
  * قاعدة البيانات لا تُجيب: 503 وكوده `database_unavailable`.

الرد لا يحمل مسار ملف الترخيص ولا اسم عميل ولا رسالة الطبقة الداخلية: هذه
مسارات وبيانات سيرفر، والفحص يُقرأ من أي مراقبة أو من `curl` بلا مصادقة.

يستخدمه `docker-compose.yml` و`docker-compose.cloud.yml` (healthcheck) وأي
مراقبة خارجية: `curl -fsS https://<DOMAIN>/api/health/`.
"""

from __future__ import annotations

import logging

from django.db import connection, transaction
from django.http import HttpRequest, JsonResponse

from . import license_gate

_logger = logging.getLogger("erp.health")

# حالات الرد. الرمز هو الفرق الذي يطلبه المشغّل: ترخيص أم عطل.
STATUS_OK = "ok"
STATUS_DEGRADED = "degraded"
STATUS_UNAVAILABLE = "unavailable"

CODE_OK = "ok"
CODE_LICENSE_READ_ONLY = "license_read_only"
CODE_LICENSE_CHECK_UNAVAILABLE = "license_check_unavailable"
CODE_DATABASE_UNAVAILABLE = "database_unavailable"

_DETAILS = {
    CODE_OK: "الخدمة تعمل والترخيص سارٍ.",
    CODE_LICENSE_READ_ONLY: (
        "الخدمة تعمل، والترخيص غير سارٍ — البرنامج في وضع القراءة فقط "
        "(القراءة والنسخ الاحتياطي والاسترجاع والتصدير تعمل، والكتابة مقفولة). "
        "هذا ليس عطلًا في الخادم."
    ),
    CODE_LICENSE_CHECK_UNAVAILABLE: (
        "تعذّر فحص الترخيص بسبب عطل فني في الخادم — هذا عطل، وليس رفضًا لصلاحية "
        "الترخيص. راجع سجل الخادم وملف الترخيص ثم أعد المحاولة."
    ),
    CODE_DATABASE_UNAVAILABLE: ("قاعدة البيانات لا تُجيب — عطل في قاعدة البيانات أو الاتصال بها، وليس مشكلة ترخيص."),
}


def database_ok() -> bool:
    """هل تُجيب قاعدة البيانات؟ استعلام واحد رخيص.

    داخل `transaction.atomic()` فرعية: ATOMIC_REQUESTS يغلّف الطلب كله في
    معاملة، وفشل استعلام داخلها يسمّمها فيصير الخروج منها خطأ 500 بدل رد
    صحة نظيف. الـsavepoint الداخلي يعزل الفشل ويترك المعاملة صالحة.
    """
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
    except Exception:  # noqa: BLE001 — أي فشل هنا يعني «لا تُجيب»، لا استثناء يخرج للمستخدم
        _logger.warning("health: قاعدة البيانات لا تُجيب", exc_info=True)
        return False
    return True


def license_state() -> dict:
    """حالة الترخيص كما تُعرض في الفحص — بلا رسائل داخلية ولا مسارات."""
    if license_gate.skip_reason():
        # البوابة متوقفة صراحة (اختبارات، أمر إداري، أو LICENSE_ENFORCEMENT=off):
        # لا ترخيص يُفحص، ولا يصح اعتبار ذلك عطلًا.
        return {"enforced": False, "ok": True, "reason": "disabled", "code": CODE_OK}
    try:
        status = license_gate.license_status()
    except Exception:  # noqa: BLE001 — الفحص نفسه تعطّل: هذا هو العطل الذي نميّزه
        _logger.exception("health: تعذّر فحص الترخيص")
        return {
            "enforced": True,
            "ok": False,
            "reason": "error",
            "code": CODE_LICENSE_CHECK_UNAVAILABLE,
        }
    return {
        "enforced": True,
        "ok": bool(status["ok"]),
        "reason": status["reason"],
        "code": license_gate.reason_code(status),
    }


def health_payload() -> dict:
    """الحالة الكاملة + كود واحد يسمّي السبب صريحًا."""
    license_ = license_state()
    db_ok = database_ok()
    if not db_ok:
        status, code = STATUS_UNAVAILABLE, CODE_DATABASE_UNAVAILABLE
    elif license_["code"] == CODE_LICENSE_CHECK_UNAVAILABLE:
        status, code = STATUS_UNAVAILABLE, CODE_LICENSE_CHECK_UNAVAILABLE
    elif license_["code"] == CODE_LICENSE_READ_ONLY:
        status, code = STATUS_DEGRADED, CODE_LICENSE_READ_ONLY
    else:
        status, code = STATUS_OK, CODE_OK
    return {
        "status": status,
        "code": code,
        "detail": _DETAILS[code],
        "license": license_,
        "database": "ok" if db_ok else "unavailable",
    }


def health_view(request: HttpRequest) -> JsonResponse:
    """GET /api/health/ — بلا مصادقة: 200 حين يخدم (ولو قراءة فقط)، و503 لعطل."""
    if request.method not in ("GET", "HEAD"):
        return JsonResponse(
            {"detail": "الفحص يقبل GET فقط."},
            status=405,
            json_dumps_params={"ensure_ascii": False},
        )
    payload = health_payload()
    response = JsonResponse(
        payload,
        status=503 if payload["status"] == STATUS_UNAVAILABLE else 200,
        json_dumps_params={"ensure_ascii": False},
    )
    response["Cache-Control"] = "no-store"
    response["X-Health-Code"] = payload["code"]
    return response
