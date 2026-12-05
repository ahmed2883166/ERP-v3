"""تأكيد صريح لترحيل يُنزل رصيد الخزينة تحت الصفر.

المستخدم يوافق على التحذير في الواجهة، فتُعاد المحاولة نفسها مع
ترويسة ``X-Confirm-Negative-Treasury: true`` (أو حقل JSON
``confirm_negative_treasury: true``). الوسيط يلتقط التأكيد ويضعه في
متغير سياق يقرأه ``post_journal`` المركزي — فلا حاجة لتمرير علم عبر
كل طبقات الخدمات، ولا يمكن تجاوز التحذير بصمت: بلا تأكيد صريح في
الطلب نفسه يتوقف الترحيل برد 409.
"""

import contextvars
import json

_confirm_negative_treasury = contextvars.ContextVar("confirm_negative_treasury", default=False)

_TRUE_VALUES = {"1", "true", "yes"}


def negative_treasury_confirmed() -> bool:
    return bool(_confirm_negative_treasury.get())


def set_negative_treasury_confirmed(value: bool):
    return _confirm_negative_treasury.set(bool(value))


def reset_negative_treasury_confirmed(token) -> None:
    _confirm_negative_treasury.reset(token)


def _request_confirms(request) -> bool:
    header = request.headers.get("X-Confirm-Negative-Treasury", "")
    if str(header).strip().lower() in _TRUE_VALUES:
        return True
    content_type = request.headers.get("Content-Type", "")
    if "application/json" in content_type and request.method in {"POST", "PUT", "PATCH"}:
        try:
            body = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return False
        if isinstance(body, dict):
            value = body.get("confirm_negative_treasury")
            return value is True or str(value).strip().lower() in _TRUE_VALUES
    return False


class NegativeTreasuryConfirmationMiddleware:
    """يلتقط تأكيد الرصيد السالب من الطلب الحالي فقط."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = set_negative_treasury_confirmed(_request_confirms(request))
        try:
            return self.get_response(request)
        finally:
            reset_negative_treasury_confirmed(token)
