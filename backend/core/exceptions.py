"""معالج استثناءات موحد لواجهات API.

DRF لا يحوّل `django.core.exceptions.ValidationError` إلى رد 400 —
يتركه 500. هذا المعالج يحوّل أخطاء تحقق النماذج (full_clean، وحماية
الحفظ في save) إلى 400 واضحة تحمل رسائل التحقق نفسها، ويترك بقية
الاستثناءات لمعالج DRF الافتراضي.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.views import exception_handler as drf_exception_handler


def erp_exception_handler(exc, context):
    if isinstance(exc, DjangoValidationError):
        if hasattr(exc, "message_dict"):
            detail = exc.message_dict
        elif hasattr(exc, "messages"):
            detail = exc.messages
        else:
            detail = str(exc)
        return drf_exception_handler(DRFValidationError(detail), context)
    return drf_exception_handler(exc, context)
