import logging

from django.urls import path
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from . import login_security, mfa
from .email_change_views import change_email, confirm_email_change_view
from .mfa_views import (
    mfa_disable,
    mfa_enable,
    mfa_recovery,
    mfa_recovery_codes,
    mfa_setup,
    mfa_status,
    mfa_verify,
)
from .password_reset import exchange_reset_token, forgot_password, reset_password
from .serializers import UserSerializer
from .session_auth import (
    MODE_SESSION,
    auth_mode_for,
    auth_payload,
    csrf_cookie,
    exchange_session,
    start_session,
)
from .views import _client_ip, change_password, logout, me, update_theme


logger = logging.getLogger(__name__)


def _throttle_unavailable(stage):
    logger.error("مخزن عدّاد محاولات الدخول غير متاح (%s) — رُفض الطلب", stage)
    response = Response(
        {"detail": "خدمة تسجيل الدخول غير متاحة مؤقتًا. حاول مرة أخرى بعد دقائق أو راجع مدير النظام."},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )
    response["Retry-After"] = "60"
    return response


def _release_reservation(username, ip):
    """إرجاع حجز المحاولة بعد صحة كلمة المرور — فشل العدّاد لا يمنع الدخول."""
    try:
        login_security.release_reserved(username, ip)
    except Exception:
        logger.exception("تعذّر إرجاع حجز محاولة الدخول بعد صحة كلمة المرور")


class LoginWithUserView(ObtainAuthToken):
    """تسجيل الدخول: التوكن وبيانات المستخدم معًا كما تتوقع الواجهة."""

    def post(self, request, *args, **kwargs):
        # الدخول نفسه طلب غير آمن: في وضع الجلسة نطلب شهادة CSRF قبل فحص
        # كلمة المرور أصلًا، وإلا أمكن لصفحة أخرى أن تسجّل دخول الضحية
        # بحساب المهاجم (login CSRF).
        if auth_mode_for(request) == MODE_SESSION:
            try:
                SessionAuthentication().enforce_csrf(request)
            except PermissionDenied:
                return Response(
                    {
                        "detail": "شهادة الحماية (CSRF) مفقودة أو منتهية. أعد تحميل الصفحة وحاول مرة أخرى، "
                        "وتأكد أن المتصفح يسمح بكوكيز هذا الموقع."
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )
        ip = _client_ip(request)
        username = str(request.data.get("username") or "")
        # أثناء الحظر لا تُفحص كلمة المرور أصلًا (الصحيحة أيضًا تُرفض).
        # فشل مخزن العدّاد = رفض صريح (fail-closed) لا سماح صامت.
        try:
            remaining = login_security.check_locked(username, ip)
        except Exception:
            return _throttle_unavailable("check")
        if remaining:
            login_security.record_blocked_attempt(username, ip, remaining)
            response = Response(
                {"detail": "محاولات دخول فاشلة كثيرة. حاول مرة أخرى بعد قليل.", "retry_after": remaining},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
            response["Retry-After"] = str(remaining)
            return response
        # حجز المحاولة قبل فحص كلمة المرور: الفحص وحده كان يُقرأ فقط، فطلبات
        # متوازية على الحساب نفسه تمر كلها قبل أن يسجّل أيها فشله. الحجز
        # ذريّ فالمحاولة الزائدة عن الحد تُرفض فورًا.
        try:
            reserved_seconds = login_security.reserve_attempt(username, ip)
        except Exception:
            return _throttle_unavailable("reserve")
        if reserved_seconds:
            login_security.record_blocked_attempt(username, ip, reserved_seconds)
            response = Response(
                {"detail": "محاولات دخول فاشلة كثيرة. حاول مرة أخرى بعد قليل.", "retry_after": reserved_seconds},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
            response["Retry-After"] = str(reserved_seconds)
            return response
        serializer = self.serializer_class(data=request.data, context={"request": request})
        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError as exc:
            # نرجع الاستجابة (لا نرفع الاستثناء) كي لا تتراجع معاملة الطلب
            # بعدّاد الفشل وسجل التدقيق.
            from .models import User

            known = User.objects.filter(username__iexact=username.strip()).first() if username.strip() else None
            try:
                login_security.record_failure(username, ip, user=known, reserved=True)
            except Exception:
                return _throttle_unavailable("record")
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        user = serializer.validated_data["user"]
        # المصادقة الثانية (TOTP) تسبق إصدار رمز الجلسة: من فعّل جهازًا لا
        # يدخل بكلمة المرور وحدها، ومن كان مشرفًا عامًا بلا جهاز لا يُصدر له
        # رمز جلسة أصلًا — رمز تسجيل مؤقت يفتح مساري setup/enable فقط.
        if mfa.is_enrolled(user):
            _challenge, challenge_token = mfa.create_challenge(user, ip)
            # كلمة المرور صحيحة والخطوة الثانية هي الحارس: يُرجَع الحجز.
            _release_reservation(username, ip)
            return Response(
                {
                    "mfa_required": True,
                    "challenge_token": challenge_token,
                    "expires_in": mfa.CHALLENGE_TTL_SECONDS,
                    "user": {"username": user.username},
                }
            )
        if mfa.enrollment_required(user):
            _release_reservation(username, ip)
            return Response(
                {
                    "mfa_enrollment_required": True,
                    "enrollment_token": mfa.enrollment_token(user),
                    "expires_in": mfa.ENROLLMENT_TOKEN_MAX_AGE,
                    "user": UserSerializer(user).data,
                }
            )
        try:
            login_security.record_success(user, username, ip, reserved=True)
        except Exception:
            # الفحص نجح قبل قليل وكلمة المرور صحيحة؛ فشل تصفير العدّاد لا يفتح ثغرة.
            logger.exception("تعذّر تحديث عدّاد الدخول بعد نجاح الدخول")
        # الواجهة: جلسة بكوكي HttpOnly بلا رمز إطلاقًا.
        # أي عميل آخر (POS/سكربت/تكامل): رمز كما كان تمامًا.
        if auth_mode_for(request) == MODE_SESSION:
            start_session(request, user)
        return Response(auth_payload(request, user))


urlpatterns = [
    path("login/", LoginWithUserView.as_view(), name="login"),
    # كوكي CSRF قبل أول طلب غير آمن، وتبديل رمز قائم بجلسة كوكي.
    path("csrf/", csrf_cookie, name="csrf-cookie"),
    path("session/", exchange_session, name="session-exchange"),
    path("logout/", logout, name="logout"),
    path("me/", me, name="me"),
    path("change-password/", change_password, name="change-password"),
    path("theme/", update_theme, name="theme"),
    path("forgot-password/", forgot_password, name="forgot-password"),
    # الرمز لا يعيش في العنوان: الصفحة تصرفه بجلسة استعادة قصيرة.
    path("reset-session/", exchange_reset_token, name="reset-session"),
    path("reset-password/", reset_password, name="reset-password"),
    # تغيير البريد: طلب من صاحب الحساب، وتأكيد من رابط الرسالة.
    path("change-email/", change_email, name="change-email"),
    path("confirm-email-change/", confirm_email_change_view, name="confirm-email-change"),
    # المصادقة الثنائية (TOTP): التسجيل، التحقق عند الدخول، الاسترجاع، والتعطيل.
    path("mfa/setup/", mfa_setup, name="mfa-setup"),
    path("mfa/enable/", mfa_enable, name="mfa-enable"),
    path("mfa/verify/", mfa_verify, name="mfa-verify"),
    path("mfa/recovery/", mfa_recovery, name="mfa-recovery"),
    path("mfa/status/", mfa_status, name="mfa-status"),
    path("mfa/disable/", mfa_disable, name="mfa-disable"),
    path("mfa/recovery-codes/", mfa_recovery_codes, name="mfa-recovery-codes"),
]
