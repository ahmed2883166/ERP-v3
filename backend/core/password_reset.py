"""إعادة تعيين كلمة المرور بالبريد: رابط ← جلسة قصيرة ← كلمة جديدة.

الرموز لا تعيش في عنوان الصفحة: رابط البريد يحمل الرمز في جزء fragment
(بعد #) فلا يصل إلى سجلات السيرفر ولا إلى Referer، والصفحة تصرفه فورًا
بجلسة استعادة قصيرة محفوظة على السيرفر — والجلسة هي المرجع في التحقق،
لا ما تحمله الصفحة.

الترتيب مهم: يُرسَل الرابط الجديد أولًا، ولا تُلغى الرموز السابقة إلا بعد
نجاح الإرسال. لو فشل الإرسال يظل الرابط القديم صالحًا، بدل أن يصبح
المستخدم بلا أي رابط شغّال.

ولا يُرسَل رابط الاستعادة إلا إلى بريد مؤكَّد ولا تغيير معلّق له: بريد
قيد التغيير يعني أن ملكية صندوق البريد موضع شك، والطريق الآمن وقتها هو
كلمة مرور مؤقتة من مدير النظام.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from audit.services import log_action

from .models import PasswordResetSession, PasswordResetToken, User
from .password_policy import password_refusal
from .privacy_headers import no_store

# المسار انتقل من core.views إلى هذا الملف، لكن اسم اللوجر بقي كما هو:
# أي تنبيه أو مراقبة أو اختبار مضبوط على core.views يستمر في العمل.
logger = logging.getLogger("core.views")

# رد عام دائمًا حتى لا يُكشف وجود الحساب أو بريده.
GENERIC_FORGOT = (
    "إذا كان الحساب موجودًا وله بريد إلكتروني مسجل، ستصلك رسالة لإعادة تعيين كلمة المرور. "
    "إن لم تصلك الرسالة، اطلب من مدير النظام إعادة تعيين كلمة المرور من صفحة المستخدمين."
)

INVALID_LINK = "الرابط غير صالح أو منتهي الصلاحية. اطلب رابطًا جديدًا أو راجع مدير النظام."
EXPIRED_SESSION = "انتهت جلسة الاستعادة أو استُخدمت من قبل. افتح الرابط من الرسالة مرة أخرى أو اطلب رابطًا جديدًا."
TOO_MANY = "محاولات كثيرة في وقت قصير — حاول بعد قليل."

# حد إساءة على مسارات الرموز: كل طلب يفتح استعلامًا على الجداول، ورموز
# عشوائية لا تُخمَّن — الحد يمنع استنزاف القاعدة لا يمنع مستخدمًا حقيقيًا.
RESET_EXCHANGE_LIMIT_PER_HOUR = 60
RESET_PASSWORD_LIMIT_PER_HOUR = 60

RESET_TOKEN_TTL = timedelta(hours=1)
RESET_SESSION_TTL = timedelta(minutes=15)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _rate_limited(key: str, limit: int) -> bool:
    from .views import _rate_limited as rate_limited

    return rate_limited(key, limit)


def _client_ip(request) -> str:
    from .views import _client_ip as client_ip

    return client_ip(request)


def _audit(user, event: str, details: dict | None = None) -> None:
    log_action(
        user=user,
        company=user.company,
        action="update",
        resource_type="user",
        object_id=user.pk,
        label=user.username,
        details={"event": event, **(details or {})},
    )


def _reset_link(request, raw_token: str) -> str:
    """رابط الصفحة: الرمز بعد # فلا يُرسَل إلى السيرفر ولا يُسجَّل."""
    base = request.build_absolute_uri("/reset-password")
    return f"{base}#token={raw_token}"


def _reset_refusal_reason(user) -> str:
    """سبب الامتناع عن إرسال رابط الاستعادة لهذا الحساب (نص فارغ = مسموح)."""
    if not user.email:
        return "no_email"
    if not user.email_verified:
        return "unverified_email"
    if user.pending_email:
        return "pending_email_change"
    if not user.company_id:
        return "no_company"
    return ""


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def forgot_password(request):
    """طلب رابط إعادة تعيين كلمة المرور بالبريد — رد عام دائمًا."""
    identifier = (request.data.get("identifier") or "").strip()
    # حد إساءة: 5 طلبات/ساعة لكل معرّف + IP عميل حقيقي (XFF من
    # بروكسي موثوق فقط)، والرد يبقى عامًا دائمًا.
    if _rate_limited(f"forgot-password:{identifier.lower()}|{_client_ip(request)}", limit=5):
        return Response({"detail": GENERIC_FORGOT})
    if identifier:
        # أكثر من حساب نشط يطابق المعرّف (بريد مكرر من بيانات قديمة سبقت
        # قيد التفرّد): أخذ «أول» مستخدم يرسل الرابط لحساب عشوائي قد لا
        # يملكه الطالب. المعرّف الملتبس يُرفض ويُسجَّل للمدير.
        matches = list(
            User.objects.filter(Q(username__iexact=identifier) | Q(email__iexact=identifier), is_active=True)
            .select_related("company")
            .order_by("id")[:2]
        )
        user = matches[0] if matches else None
        ambiguous = len(matches) > 1
        refusal = _reset_refusal_reason(user) if user is not None else "unknown"
        if ambiguous and user is not None:
            refusal = "ambiguous_identifier"
        smtp_unconfigured = (
            settings.EMAIL_BACKEND.endswith("smtp.EmailBackend")
            and not settings.EMAIL_HOST_USER
            and settings.EMAIL_HOST in ("", "localhost")
        )
        if user is not None and refusal and refusal != "unknown":
            # الرفض مسجَّل للمدير، والرد يبقى عامًا كما هو.
            _audit(user, "password_reset_refused", {"reason": refusal, "requested_by": identifier})
        if user is not None and not refusal and smtp_unconfigured:
            # كان الرد عامًا والفشل صامتًا تمامًا: المستخدم ينتظر رسالة لا
            # تأتي، والمدير لا يجد أثرًا. السجل يقول السبب بلا كشف الحساب.
            logger.error("بريد إعادة التعيين لم يُرسل: خادم SMTP غير مضبوط (المستخدم %s)", user.pk)
            _audit(user, "password_reset_send_skipped", {"reason": "smtp_unconfigured"})
        if user is not None and not refusal and not smtp_unconfigured:
            raw_token = secrets.token_urlsafe(32)
            body = (
                f"مرحبًا {user.first_name or user.username}،\n\n"
                "طلبت إعادة تعيين كلمة المرور. افتح الرابط التالي خلال ساعة واحدة:\n"
                f"{_reset_link(request, raw_token)}\n\n"
                "الرابط يعمل مرة واحدة فقط. إن لم تطلب ذلك، تجاهل هذه الرسالة."
            )
            # الإرسال أولًا: لو فشل، تبقى الرموز السابقة صالحة ولا يُنشأ رمز جديد.
            from notifications.services import send_notification_email

            sent = send_notification_email(
                company=user.company,
                to=user.email,
                subject="إعادة تعيين كلمة مرور ERP-v3",
                body=body,
                event="password_reset",
                related_type="user",
                related_id=user.pk,
            )
            if not sent:
                # لا ابتلاع صامت: الرد يبقى عامًا للمستخدم، والفشل يُسجَّل للمدير.
                logger.error(
                    "فشل إرسال بريد إعادة تعيين كلمة المرور للمستخدم %s (شركة %s)",
                    user.pk,
                    user.company_id,
                )
                _audit(user, "password_reset_send_failed", {"to": user.email})
            else:
                with transaction.atomic():
                    fresh = PasswordResetToken.objects.create(
                        user=user,
                        token_hash=_hash(raw_token),
                        expires_at=timezone.now() + RESET_TOKEN_TTL,
                    )
                    # إبطال ما قبل الجديد — بعد نجاح الإرسال فقط.
                    PasswordResetToken.objects.filter(user=user, used_at__isnull=True).exclude(pk=fresh.pk).update(
                        used_at=timezone.now()
                    )
                    _audit(user, "password_reset_requested", {"to": user.email})
    return Response({"detail": GENERIC_FORGOT})


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def exchange_reset_token(request):
    """يبدّل رمز الرابط بجلسة استعادة قصيرة — الرمز يُستهلك هنا مرة واحدة."""
    raw_token = (request.data.get("token") or "").strip()
    if not raw_token:
        return Response({"detail": INVALID_LINK}, status=status.HTTP_400_BAD_REQUEST)
    if _rate_limited(f"reset-exchange:{_client_ip(request)}", RESET_EXCHANGE_LIMIT_PER_HOUR):
        return Response({"detail": TOO_MANY}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    now = timezone.now()
    raw_session = secrets.token_urlsafe(32)
    with transaction.atomic():
        reset = (
            PasswordResetToken.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(token_hash=_hash(raw_token), used_at__isnull=True, expires_at__gt=now)
            .first()
        )
        if reset is None or not reset.user.is_active:
            return Response({"detail": INVALID_LINK}, status=status.HTTP_400_BAD_REQUEST)
        user = reset.user
        # الرمز أحادي الاستخدام: يُستهلك عند الصرف فلا يعمل رابط ثانٍ.
        reset.used_at = now
        reset.save(update_fields=["used_at"])
        PasswordResetSession.objects.filter(user=user, used_at__isnull=True).update(used_at=now)
        PasswordResetSession.objects.create(
            user=user,
            session_hash=_hash(raw_session),
            expires_at=now + RESET_SESSION_TTL,
        )
        _audit(user, "password_reset_session_issued", {"expires_in": int(RESET_SESSION_TTL.total_seconds())})
    return Response(
        {
            "reset_session": raw_session,
            "expires_in": int(RESET_SESSION_TTL.total_seconds()),
            "detail": "تم التحقق من الرابط. اكتب كلمة المرور الجديدة.",
        }
    )


def _apply_new_password(user, new_password: str, *, session=None, reset=None) -> None:
    """يعيّن كلمة المرور ويُبطل كل ما كان صالحًا قبلها."""
    now = timezone.now()
    user.set_password(new_password)
    user.must_change_password = False
    user.save(update_fields=["password", "must_change_password"])
    if session is not None:
        session.used_at = now
        session.save(update_fields=["used_at"])
    if reset is not None:
        reset.used_at = now
        reset.save(update_fields=["used_at"])
    PasswordResetSession.objects.filter(user=user, used_at__isnull=True).update(used_at=now)
    PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=now)
    Token.objects.filter(user=user).delete()
    from .login_security import clear_account

    clear_account(user.username)
    _audit(user, "password_reset_by_email", {"via": "session" if session is not None else "token"})


@api_view(["POST"])
@permission_classes([AllowAny])
@no_store
def reset_password(request):
    """تعيين كلمة مرور جديدة بجلسة الاستعادة (أو برمز الرابط للتوافق القديم)."""
    new_password = request.data.get("new_password") or ""
    confirm_password = request.data.get("confirm_password")
    session_raw = (request.data.get("reset_session") or "").strip()
    token_raw = (request.data.get("token") or "").strip()
    if _rate_limited(f"reset-password:{_client_ip(request)}", RESET_PASSWORD_LIMIT_PER_HOUR):
        return Response({"detail": TOO_MANY}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    if len(new_password) < 6:
        return Response({"detail": "كلمة المرور الجديدة 6 أحرف فأكثر."}, status=status.HTTP_400_BAD_REQUEST)
    if confirm_password is not None and confirm_password != new_password:
        return Response({"detail": "تأكيد كلمة المرور غير مطابق."}, status=status.HTTP_400_BAD_REQUEST)
    now = timezone.now()

    if session_raw:
        with transaction.atomic():
            session = (
                PasswordResetSession.objects.select_for_update(of=("self",))
                .select_related("user")
                .filter(session_hash=_hash(session_raw), used_at__isnull=True, expires_at__gt=now)
                .first()
            )
            if session is None or not session.user.is_active:
                return Response({"detail": EXPIRED_SESSION}, status=status.HTTP_400_BAD_REQUEST)
            # مدققات Django تحتاج صاحب الكلمة (فحص التشابه) — تُستدعى بعد
            # تحديد المستخدم وقبل تعيين أي شيء.
            refusal = password_refusal(new_password, user=session.user)
            if refusal:
                return Response({"detail": refusal}, status=status.HTTP_400_BAD_REQUEST)
            _apply_new_password(session.user, new_password, session=session)
        return Response({"detail": "تم تعيين كلمة المرور الجديدة. سجّل دخولك بها الآن."})

    if not token_raw:
        return Response({"detail": INVALID_LINK}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        # RISK-018: قفل صف الرمز داخل المعاملة — طلبان متزامنان بالرمز
        # نفسه يتسلسلان والثاني يرى used_at فيُرفض.
        reset = (
            PasswordResetToken.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(token_hash=_hash(token_raw), used_at__isnull=True, expires_at__gt=now)
            .first()
        )
        if reset is None or not reset.user.is_active:
            return Response({"detail": INVALID_LINK}, status=status.HTTP_400_BAD_REQUEST)
        refusal = password_refusal(new_password, user=reset.user)
        if refusal:
            return Response({"detail": refusal}, status=status.HTTP_400_BAD_REQUEST)
        _apply_new_password(reset.user, new_password, reset=reset)
    return Response({"detail": "تم تعيين كلمة المرور الجديدة. سجّل دخولك بها الآن."})
