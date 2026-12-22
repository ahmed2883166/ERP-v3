"""مسارات المصادقة الثنائية: التسجيل، التحقق عند الدخول، الاسترجاع، والتعطيل.

نمط المسارات يتبع بقية مسارات المصادقة في `core.auth_urls` (دوال @api_view
تحت /auth/)، والرسائل عربية كما في بقية النظام.

مسار الدخول كاملًا:
1. POST /auth/login/ — كلمة المرور. لو للمستخدم جهاز مؤكد: يرجع
   `mfa_required` + `challenge_token` وبلا رمز جلسة. ولو كان مشرفًا عامًا
   بلا جهاز: يرجع `mfa_enrollment_required` + `enrollment_token` (يفتح
   التسجيل وحده) وبلا رمز جلسة.
2. POST /auth/mfa/verify/ — الكود من التطبيق، أو
   POST /auth/mfa/recovery/ — رمز استرجاع لمرة واحدة. كلاهما يرجع رمز
   الجلسة وبيانات المستخدم.
"""

from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from . import login_security, mfa
from .models import MfaDevice
from .privacy_headers import no_store
from .session_auth import MODE_SESSION, auth_mode_for, auth_payload, start_session
from .views import _client_ip


def _error(exc):
    return Response({"detail": exc.message, "code": exc.code}, status=exc.status)


def _target_user(request):
    """المستخدم المستهدف: صاحب رمز التسجيل (غير مصادق) أو المستخدم الحالي.

    رمز التسجيل موقَّع ومحدود بـ١٥ دقيقة، ولا يصلح رمزَ جلسة: مساراه
    الوحيدان هما setup/enable.
    """
    # الجسم وحده: رمز في العنوان يُكتب في سجلات الخادم وسجل المتصفح.
    raw = request.data.get("enrollment_token") or ""
    if raw:
        user = mfa.user_from_enrollment_token(raw)
        if user is None:
            raise AuthenticationFailed(
                "رمز التسجيل غير صالح أو انتهت مدته. سجّل الدخول من جديد.", code="enrollment_token_invalid"
            )
        return user, True
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        raise AuthenticationFailed("سجّل الدخول أولًا، أو ابدأ من صفحة الدخول لتسجيل جهازك.", code="not_authenticated")
    return user, False


def _finish_login(user, request):
    """إتمام الدخول بعد المصادقة الثانية: تصفير العدّاد ثم فتح جلسة/إصدار رمز.

    المصادقة الثانية تمّت هنا، فمن حق هذه اللحظة وحدها أن تفتح جلسة للواجهة
    أو تصدر رمزًا لأي عميل آخر — كما في مسار الدخول نفسه.
    """
    try:
        login_security.record_success(user, user.username, _client_ip(request))
    except Exception:  # pragma: no cover - فشل العدّاد لا يمنع دخولًا تحقّق كاملًا
        pass
    if auth_mode_for(request) == MODE_SESSION:
        start_session(request, user)
    return Response(auth_payload(request, user))


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def mfa_setup(request):
    """بدء تسجيل جهاز: سر جديد + رابط otpauth + صورة QR + المفتاح اليدوي."""
    user, _via_token = _target_user(request)
    try:
        result = mfa.start_enrollment(user, name=request.data.get("name") or "")
    except mfa.MfaError as exc:
        return _error(exc)
    return Response(
        {
            "username": user.username,
            "issuer": mfa.ISSUER,
            "secret": result["secret"],
            "otpauth_uri": result["otpauth_uri"],
            "qr_svg": result["qr_svg"],
            "digits": mfa.DIGITS,
            "period": mfa.STEP_SECONDS,
            "algorithm": "SHA1",
        }
    )


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def mfa_enable(request):
    """تأكيد الجهاز بكود من التطبيق، وإصدار رموز الاسترجاع (تُعرض مرة واحدة)."""
    user, via_enrollment_token = _target_user(request)
    try:
        device, codes = mfa.confirm_enrollment(user, request.data.get("code"))
    except mfa.MfaError as exc:
        return _error(exc)
    payload = {
        "detail": "تم تفعيل المصادقة الثنائية على هذا الحساب.",
        "enrolled": True,
        "device": device.name or "جهاز",
        "recovery_codes": codes,
        "recovery_codes_note": "احفظ هذه الرموز الآن — لن تُعرض مرة أخرى، وكل رمز يعمل مرة واحدة.",
    }
    if via_enrollment_token:
        # مشرف عام أكمل تسجيله: يدخل مباشرة بدل إعادة كلمة المرور.
        try:
            login_security.record_success(user, user.username, _client_ip(request))
        except Exception:  # pragma: no cover
            pass
        if auth_mode_for(request) == MODE_SESSION:
            start_session(request, user)
        payload.update(auth_payload(request, user))
    return Response(payload)


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def mfa_verify(request):
    """الخطوة الثانية للدخول: كود TOTP صحيح → رمز جلسة."""
    try:
        user = mfa.verify_challenge(request.data.get("challenge_token"), request.data.get("code"))
    except mfa.MfaError as exc:
        return _error(exc)
    return _finish_login(user, request)


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def mfa_recovery(request):
    """الدخول برمز استرجاع (فقدان الجهاز): لمرة واحدة، ثم يُحرق."""
    try:
        user = mfa.use_recovery_code(request.data.get("challenge_token"), request.data.get("code"))
    except mfa.MfaError as exc:
        return _error(exc)
    return _finish_login(user, request)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
@no_store
def mfa_status(request):
    """حالة المصادقة الثنائية للمستخدم الحالي — تعرضها شاشة الإعدادات."""
    user = request.user
    device = MfaDevice.objects.filter(user=user, confirmed_at__isnull=False).first()
    return Response(
        {
            "enrolled": device is not None,
            "required": mfa.enrollment_required(user),
            "device": (device.name or "جهاز") if device else "",
            "last_used_at": device.last_used_at if device else None,
            "recovery_codes_left": mfa.recovery_codes_left(user),
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@no_store
def mfa_disable(request):
    """تعطيل المصادقة الثنائية: كلمة المرور + كود الجهاز الحالي."""
    try:
        mfa.disable_mfa(
            request.user,
            request.data.get("password"),
            request.data.get("code"),
            ip=_client_ip(request),
        )
    except mfa.MfaError as exc:
        return _error(exc)
    return Response(
        {
            "detail": "تم تعطيل المصادقة الثنائية.",
            "enrolled": False,
            "required": mfa.enrollment_required(request.user),
        }
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@no_store
def mfa_recovery_codes(request):
    """إعادة توليد رموز الاسترجاع (تُبطل القديمة) بكلمة المرور وكود الجهاز."""
    try:
        codes = mfa.regenerate_recovery_codes(
            request.user,
            request.data.get("password"),
            request.data.get("code"),
            ip=_client_ip(request),
        )
    except mfa.MfaError as exc:
        return _error(exc)
    return Response(
        {
            "detail": "تم إصدار رموز استرجاع جديدة، والقديمة لم تعد تعمل.",
            "recovery_codes": codes,
            "recovery_codes_note": "احفظ هذه الرموز الآن — لن تُعرض مرة أخرى.",
            "generated_at": timezone.now(),
        },
        status=status.HTTP_200_OK,
    )
