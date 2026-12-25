"""واجهات تغيير البريد: طلب من صاحب الحساب، وتأكيد من رابط البريد."""

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .email_change import (
    EmailChangeError,
    confirm_email_change,
    normalize_email,
    rate_limited,
    request_email_change,
)
from .privacy_headers import no_store

MAX_PASSWORD_ATTEMPTS_PER_HOUR = 10
MAX_CONFIRM_ATTEMPTS_PER_HOUR = 60


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@no_store
def change_email(request):
    """طلب تغيير البريد من صاحب الحساب — بكلمة المرور الحالية، ثم تحقق بالبريد."""
    user = request.user
    new_email = request.data.get("email") or request.data.get("new_email") or ""
    current_password = request.data.get("current_password") or ""
    if rate_limited(f"change-email-password:{user.pk}", MAX_PASSWORD_ATTEMPTS_PER_HOUR):
        return Response(
            {"detail": "محاولات كثيرة في وقت قصير — حاول بعد قليل."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    if not user.check_password(current_password):
        # كلمة المرور الحالية شرط: جلسة مسروقة وحدها لا تكفي لبدء تغيير البريد.
        return Response({"detail": "كلمة المرور الحالية غير صحيحة."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        pending = request_email_change(user, new_email, actor=user, request=request)
    except EmailChangeError as exc:
        return Response({"detail": exc.message, "code": exc.code}, status=status.HTTP_400_BAD_REQUEST)
    return Response(
        {
            "detail": (
                f"أرسلنا رابط تأكيد إلى {pending}. بريدك الحالي يظل هو الفعّال حتى تفتح رابط التأكيد، "
                "لكن روابط إعادة تعيين كلمة المرور موقوفة بالبريد ما دام طلب التغيير معلّقًا — "
                "إن احتجت استعادة كلمة المرور الآن فاطلب من مدير النظام كلمة مرور مؤقتة."
            ),
            "pending_email": pending,
            "email": user.email,
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def confirm_email_change_view(request):
    """تأكيد البريد المعلّق من رابط الرسالة — يعمل بلا تسجيل دخول."""
    token = (request.data.get("token") or "").strip()
    from core.views import _client_ip, _rate_limited

    if _rate_limited(f"confirm-email:{_client_ip(request)}", MAX_CONFIRM_ATTEMPTS_PER_HOUR):
        return Response(
            {"detail": "محاولات كثيرة في وقت قصير — حاول بعد قليل."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    try:
        user = confirm_email_change(token, request=request)
    except EmailChangeError as exc:
        return Response({"detail": exc.message, "code": exc.code}, status=status.HTTP_400_BAD_REQUEST)
    return Response(
        {
            "detail": f"تم تأكيد بريدك الجديد: {normalize_email(user.email)}. صار هو بريد الحساب الفعّال.",
            "email": normalize_email(user.email),
        }
    )
