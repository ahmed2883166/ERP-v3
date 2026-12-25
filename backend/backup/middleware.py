"""بوابة كتابة أثناء الصيانة الحصرية (استعادة/تصفير).

قفل الصيانة كان يمنع نسخة/تصفيرًا أثناء التبديل، لكن كتابة مستخدم
عادية (فاتورة تُحفظ لحظة التبديل) كانت تمر ثم ينهي التبديل اتصالها
فتضيع أو تخطئ. كل طلب كتابة يأخذ القفل **مشتركًا** طوال الطلب:
الاستعادة/التصفير (حصري) لا يبدآن بينما كتابة جارية، وكتابة تبدأ
أثناءهما تُرفض 503 برسالة واضحة بدل فقد صامت. النسخة الكاملة تأخذ
القفل مشتركًا أيضًا فلا تتعارض مع الكتابات.

المستثنى: تأكيد الاستعادة/التصفير نفسهما (يحتاجان الحصري)، وطلبات
القراءة.

أقفال advisory نطاقها قاعدة بيانات واحدة، وقفل الصيانة الحصري يُؤخذ
على قاعدة `postgres` (يبقى حيًّا أثناء إعادة تسمية قاعدة البرنامج)،
فالبوابة تأخذ قفلها المشترك على القاعدة نفسها باتصال صيانة مستقل —
أخذه على اتصال Django (قاعدة البرنامج) لا يتعارض مع الحصري أبدًا.
الاتصال محفوظ لكل خيط ويُعاد استخدامه؛ موت العملية يحرّر قفل الجلسة.
"""

import threading

from django.http import JsonResponse

SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
EXEMPT_SUFFIXES = ("/backup/restore/confirm/", "/backup/reset/confirm/")

_local = threading.local()


def _gate_conn():
    conn = getattr(_local, "conn", None)
    if conn is None or conn.closed:
        # استيراد محلي: تجنّب دورة استيراد عند إقلاع الإعدادات.
        from .services import _maintenance_conn

        conn = _maintenance_conn()
        _local.conn = conn
    return conn


def _try_shared_lock(key):
    try:
        return bool(_gate_conn().execute("SELECT pg_try_advisory_lock_shared(hashtext(%s))", (key,)).fetchone()[0])
    except Exception:
        # اتصال خيط ميت (إعادة تشغيل PostgreSQL مثلًا): أعد الاتصال مرة.
        _local.conn = None
        return bool(_gate_conn().execute("SELECT pg_try_advisory_lock_shared(hashtext(%s))", (key,)).fetchone()[0])


class MaintenanceWriteGateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in SAFE_METHODS or request.path.endswith(EXEMPT_SUFFIXES):
            return self.get_response(request)
        from .services import maintenance_lock_key

        try:
            acquired = _try_shared_lock(maintenance_lock_key())
        except Exception:
            # تعذّر فحص القفل (قاعدة لا ترد) لا يحوّل كل كتابة إلى 503
            # مضلل؛ الطلب نفسه سيفشل بخطأ القاعدة الحقيقي إن كانت ميتة.
            _local.conn = None
            return self.get_response(request)
        if not acquired:
            return JsonResponse(
                {
                    "detail": (
                        "عملية صيانة جارية الآن (استعادة أو تصفير) — لم يُحفظ شيء. انتظر انتهاءها ثم أعد المحاولة."
                    )
                },
                status=503,
            )
        try:
            return self.get_response(request)
        finally:
            try:
                _gate_conn().execute("SELECT pg_advisory_unlock_shared(hashtext(%s))", (maintenance_lock_key(),))
            except Exception:
                # إغلاق الاتصال يحرر قفل الجلسة؛ لا نحجب الرد بخطأ تحرير.
                _local.conn = None
