"""معالج استثناءات موحد لواجهات API.

DRF لا يحوّل `django.core.exceptions.ValidationError` إلى رد 400 —
يتركه 500. هذا المعالج يحوّل أخطاء تحقق النماذج (full_clean، وحماية
الحفظ في save) إلى 400 واضحة تحمل رسائل التحقق نفسها، ويترك بقية
الاستثناءات لمعالج DRF الافتراضي.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models.deletion import ProtectedError, RestrictedError
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


def _protected_message(exc):
    """رسالة عربية لمستند مرتبط بمستندات تمنع حذفه (PROTECT)."""
    related = getattr(exc, "protected_objects", None) or []
    names = []
    for obj in related:
        label = str(obj)
        if label and label not in names:
            names.append(label)
    if names:
        sample = "، ".join(names[:3])
        return f"لا يمكن الحذف — هذا السجل مرتبط بمستندات أخرى: {sample}."
    return "لا يمكن الحذف — هذا السجل مرتبط بمستندات أخرى تمنعه."


def _restricted_message(exc):
    """رسالة عربية لمستند مرتبط بسجلات تمنع حذفه (RESTRICT)."""
    related = getattr(exc, "restricted_objects", None) or []
    names = []
    for obj in related:
        try:
            label = str(obj)
        except Exception:  # noqa: BLE001 — سجل بلا تمثيل نصي لا يُسقط الرد
            label = ""
        if label and label not in names:
            names.append(label)
    if names:
        sample = "، ".join(names[:3])
        return f"لا يمكن الحذف — هذا السجل مرتبط بسجلات أخرى تمنعه: {sample}."
    return "لا يمكن الحذف — هذا السجل مرتبط بسجلات أخرى تمنعه."


def erp_exception_handler(exc, context):
    # تحذير رصيد خزينة سالب: رد 409 منظم بكود تقرأه الواجهة فتطلب
    # تأكيد المستخدم وتعيد الطلب نفسه مع علم التأكيد. كشف بالسمات
    # لا باستيراد accounting (تجنبًا لاعتماد دائري عند تحميل الإعدادات).
    if getattr(exc, "code", None) in (
        "negative_treasury_confirmation_required",
        "budget_overrun_confirmation_required",
        "insurance_below_basic_confirmation_required",
        "deduction_on_payroll_payable_confirmation_required",
        "early_cheque_collection_confirmation_required",
        "negative_profit_confirmation_required",
        "partial_deduction_confirmation_required",
        # ضريبة الكشف المنفصل اتغيّرت على الوعاء التراكمي بين العرض والصرف.
        "sheet_tax_changed",
    ):
        return Response(
            {
                "code": exc.code,
                "detail": str(exc),
                "warnings": [
                    {k: str(v) for k, v in w.items()}
                    if hasattr(w, "items")
                    else {"reason": str(w[0]), "message": str(w[1])}
                    for w in exc.warnings
                ],
            },
            status=409,
        )
    # تأكيد تجاوز الموازنة بلا صلاحية: 403 صريح — ليس تحذيرًا يُعاد إرساله
    # بالعلم، بل فعل صلاحية (بند ١٦٥).
    if getattr(exc, "code", None) == "budget_overrun_confirmation_forbidden":
        return Response({"code": exc.code, "detail": str(exc)}, status=403)
    if isinstance(exc, RestrictedError):
        # حذف سجل محمي بـRESTRICT (مثل فرع عليه إسنادات أدوار): 400
        # برسالة مفهومة، لا 500 — وRestrictedError صنف فرعي من
        # IntegrityError فلا يمسكه معالج DRF.
        return Response({"detail": _restricted_message(exc)}, status=400)
    if isinstance(exc, ProtectedError):
        # حذف سجل محمي بـPROTECT: طلب غير صالح (400) برسالة مفهومة،
        # لا خطأ خادم 500.
        return Response({"detail": _protected_message(exc)}, status=400)
    if isinstance(exc, DjangoValidationError):
        if hasattr(exc, "message_dict"):
            detail = exc.message_dict
        elif hasattr(exc, "messages"):
            detail = exc.messages
        else:
            detail = str(exc)
        return drf_exception_handler(DRFValidationError(detail), context)
    return drf_exception_handler(exc, context)
