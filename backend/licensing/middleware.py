"""وسيط يحجب طلبات الـAPI عندما لا يكون الترخيص ساريًا.

حماية إضافية لبوابة wsgi/asgi: لو شُغّلت الخدمة بطريق آخر (ASGI، أو خادم
يستورد التطبيق بطريقة مختلفة) فالرد يبقى حجبًا واضحًا لا صفحات خطأ.
مسار حالة الترخيص يبقى مفتوحًا ليُقرأ سبب الحجب.
"""

from __future__ import annotations

from django.http import JsonResponse

from .guard import skip_enforcement, status

OPEN_PREFIXES = ("/api/licensing/", "/static/", "/favicon.ico")


class LicenseEnforcementMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # نفس استثناءات البوابة (اختبارات، بناء، إدارة الترخيص): الوسيط كان
        # يحجب كل نداءات الـAPI في `manage.py test` فتفشل الاختبارات كلها.
        if skip_enforcement():
            return self.get_response(request)
        current = status()
        if not current["ok"] and not request.path.startswith(OPEN_PREFIXES):
            return JsonResponse(
                {
                    "detail": current["message"],
                    "code": "license_invalid",
                    "reason": current["reason"],
                    "status_url": "/api/licensing/status/",
                },
                status=503,
                json_dumps_params={"ensure_ascii": False},
            )
        response = self.get_response(request)
        if current.get("warning"):
            response["X-ERP-License-Warning"] = "expiring"
        return response
