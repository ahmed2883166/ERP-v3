"""معالج استثناءات موحد لواجهات API.

DRF لا يحوّل `django.core.exceptions.ValidationError` إلى رد 400 —
يتركه 500. هذا المعالج يحوّل أخطاء تحقق النماذج (full_clean، وحماية
الحفظ في save) إلى 400 واضحة تحمل رسائل التحقق نفسها، ويترك بقية
الاستثناءات لمعالج DRF الافتراضي.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


def erp_exception_handler(exc, context):
    # تحذير رصيد خزينة سالب: رد 409 منظم بكود تقرأه الواجهة فتطلب
    # تأكيد المستخدم وتعيد الطلب نفسه مع علم التأكيد. كشف بالسمات
    # لا باستيراد accounting (تجنبًا لاعتماد دائري عند تحميل الإعدادات).
    if getattr(exc, "code", None) == "negative_treasury_confirmation_required":
        return Response(
            {
                "code": exc.code,
                "detail": str(exc),
                "warnings": [
                    {
                        "account_code": w["account_code"],
                        "account_name": w["account_name"],
                        "current_balance": str(w["current_balance"]),
                        "resulting_balance": str(w["resulting_balance"]),
                        "entry_date": str(w["entry_date"]),
                    }
                    for w in exc.warnings
                ],
            },
            status=409,
        )
    if isinstance(exc, DjangoValidationError):
        if hasattr(exc, "message_dict"):
            detail = exc.message_dict
        elif hasattr(exc, "messages"):
            detail = exc.messages
        else:
            detail = str(exc)
        return drf_exception_handler(DRFValidationError(detail), context)
    return drf_exception_handler(exc, context)
