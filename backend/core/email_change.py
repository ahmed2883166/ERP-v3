"""تغيير بريد المستخدم: طلب ← تحقق ← اعتماد.

قاعدة التصميم: ‏User.email لا يُكتب فيه بريد جديد قبل أن يفتح صاحبه رابط
التحقق. البريد الجديد يُحفظ في pending_email، ويظل البريد القديم هو
الفعّال — بما في ذلك روابط إعادة تعيين كلمة المرور — طول فترة الانتظار.
هكذا لا يستطيع من يملك جلسة مسروقة (أو مدير أخطأ في الكتابة) أن يحوّل
بريد حساب ثم يستقبل رابط استعادة على عنوان يملكه هو.

التوكن موقّع بـ SECRET_KEY (signing.dumps عبر TimestampSigner)، محدود
الصلاحية، ومربوط بثلاثة أشياء معًا: المستخدم (uid)، البريد الجديد نفسه
(فلا يقبل التوكن بريدًا آخر)، وسلسلة عشوائية nonce بصمتها محفوظة على
المستخدم — فالتوكن القديم يبطل عند أي طلب جديد، ولا يعمل مرتين، لأن
التأكيد يمسح nonce وpending_email.
"""

from __future__ import annotations

import hashlib
import logging
import secrets

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from audit.services import log_action

from .models import User

logger = logging.getLogger(__name__)

EMAIL_CHANGE_SALT = "core.email-change"
DEFAULT_TOKEN_MAX_AGE = 24 * 60 * 60  # 24 ساعة
MAX_REQUESTS_PER_HOUR = 5


class EmailChangeError(Exception):
    """رفض طلب تغيير أو تأكيد بريد — برسالة عربية آمنة للعرض."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_email(value) -> str:
    """توحيد البريد للمقارنة والتخزين: بلا فراغات وبحروف صغيرة."""
    return (value or "").strip().lower()


def token_max_age() -> int:
    """عمر توكن التحقق بالثواني (قابل للضبط من الإعدادات)."""
    try:
        return int(getattr(settings, "EMAIL_CHANGE_TOKEN_MAX_AGE", DEFAULT_TOKEN_MAX_AGE))
    except (TypeError, ValueError):
        return DEFAULT_TOKEN_MAX_AGE


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def rate_limited(key: str, limit: int) -> bool:
    """حد معدل مشترك مع بقية مسارات المصادقة (‏core.views._rate_limited)."""
    from .views import _rate_limited

    return _rate_limited(key, limit)


def email_in_use(new_email: str, *, exclude_user=None) -> bool:
    """البريد مستخدم في حساب آخر — فعّالًا أو معلّقًا، بلا حساسية لحالة الأحرف."""
    query = User.objects.filter(Q(email__iexact=new_email) | Q(pending_email__iexact=new_email))
    if exclude_user is not None and getattr(exclude_user, "pk", None):
        query = query.exclude(pk=exclude_user.pk)
    return query.exists()


def make_token(user, new_email: str) -> tuple[str, str]:
    """توكن موقّع + بصمة الـnonce التي تُحفظ على المستخدم."""
    nonce = secrets.token_urlsafe(24)
    payload = {"uid": user.pk, "email": normalize_email(new_email), "nonce": nonce}
    return signing.dumps(payload, salt=EMAIL_CHANGE_SALT), _hash(nonce)


def _audit(user, *, actor, event: str, details: dict | None = None) -> None:
    """حدث تدقيق لكل محاولة: مَن، ومتى (وقت السجل)، ومن بريد إلى بريد."""
    log_action(
        user=actor if getattr(actor, "pk", None) else None,
        company=user.company,
        action="update",
        resource_type="user",
        object_id=user.pk,
        label=user.username,
        details={"event": event, **(details or {})},
    )


def _confirmation_link(request, raw_token: str) -> str:
    """رابط التأكيد: الرمز في fragment فلا يصل إلى سجلات السيرفر."""
    base = request.build_absolute_uri("/confirm-email") if request is not None else "/confirm-email"
    return f"{base}#token={raw_token}"


def _send_verification(user, new_email: str, link: str) -> bool:
    """يرسل رسالة التحقق للبريد الجديد. لا يرفع استثناءً — يعيد نجاحًا أو فشلًا."""
    subject = "تأكيد البريد الإلكتروني — ERP-v3"
    hours = max(1, token_max_age() // 3600)
    body = (
        f"مرحبًا {user.first_name or user.username}،\n\n"
        "طُلب تغيير البريد الإلكتروني لحسابك إلى هذا العنوان.\n"
        f"افتح الرابط التالي خلال {hours} ساعة لتأكيده:\n"
        f"{link}\n\n"
        "لن يتغيّر بريد حسابك قبل فتح الرابط، وسيظل بريدك الحالي هو الذي تصله "
        "رسائل إعادة تعيين كلمة المرور. إن لم تطلب هذا التغيير، تجاهل الرسالة "
        "وأبلغ مدير النظام.\n"
    )
    if user.company_id:
        from notifications.services import send_notification_email

        return bool(
            send_notification_email(
                company=user.company,
                to=new_email,
                subject=subject,
                body=body,
                event="email_change",
                related_type="user",
                related_id=user.pk,
            )
        )
    try:
        from django.core.mail import send_mail

        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [new_email], fail_silently=False)
        return True
    except Exception:  # noqa: BLE001 — فشل البريد لا يكسر الطلب، ويُبلَّغ للمستخدم
        logger.exception("فشل إرسال بريد تأكيد تغيير البريد للمستخدم %s", user.pk)
        return False


def request_email_change(user, new_email, *, actor=None, request=None) -> str:
    """يطلب تغيير البريد: يرسل تحققًا للجديد، ولا يمس البريد الفعّال.

    يعيد البريد المعلّق بعد حفظه. يرفع EmailChangeError عند الرفض، ولا
    يترك أثرًا عند فشل الإرسال (لا pending ولا توكن جديد).
    """
    normalized = normalize_email(new_email)
    if not normalized:
        raise EmailChangeError("empty_email", "اكتب البريد الإلكتروني الجديد.")
    try:
        validate_email(normalized)
    except DjangoValidationError:
        raise EmailChangeError("invalid_email", "صيغة البريد الإلكتروني غير صحيحة.") from None
    if normalized == normalize_email(user.email):
        raise EmailChangeError("same_email", "هذا هو البريد المسجل للحساب بالفعل.")
    if email_in_use(normalized, exclude_user=user):
        raise EmailChangeError("email_taken", "هذا البريد مستخدم في حساب آخر.")
    if rate_limited(f"email-change:{user.pk}", MAX_REQUESTS_PER_HOUR):
        raise EmailChangeError("too_many_requests", "طلبات كثيرة في وقت قصير — حاول بعد قليل.")

    raw_token, nonce_hash = make_token(user, normalized)
    if not _send_verification(user, normalized, _confirmation_link(request, raw_token)):
        _audit(user, actor=actor, event="email_change_send_failed", details={"to": normalized})
        raise EmailChangeError(
            "send_failed",
            "تعذّر إرسال رسالة التحقق إلى البريد الجديد. لم يتغيّر شيء — حاول لاحقًا أو راجع مدير النظام.",
        )

    replaced = user.pending_email
    with transaction.atomic():
        user.pending_email = normalized
        user.pending_email_token_hash = nonce_hash
        user.pending_email_requested_at = timezone.now()
        user.save(update_fields=["pending_email", "pending_email_token_hash", "pending_email_requested_at"])
        _audit(
            user,
            actor=actor,
            event="email_change_requested",
            details={
                "from": user.email,
                "to": normalized,
                "replaced_pending": replaced or "",
                "actor_id": getattr(actor, "pk", None),
                "actor_username": getattr(actor, "username", ""),
                "self_requested": bool(getattr(actor, "pk", None) and actor.pk == user.pk),
            },
        )
    return normalized


def _reject_reason(user, new_email: str, nonce: str) -> str:
    """سبب رفض التوكن، أو نص فارغ إن كان صالحًا للاعتماد."""
    if not user.pending_email:
        return "no_pending"
    if new_email != normalize_email(user.pending_email):
        return "email_mismatch"
    if not secrets.compare_digest(_hash(nonce), user.pending_email_token_hash or ""):
        return "stale_token"
    return ""


def confirm_email_change(raw_token, *, request=None):
    """يعتمد البريد المعلّق بعد فتح رابط التحقق. يعيد المستخدم المحدَّث."""
    raw_token = (raw_token or "").strip()
    if not raw_token:
        raise EmailChangeError("missing_token", "الرابط ناقص. اطلب رابط تأكيد جديدًا.")
    try:
        payload = signing.loads(raw_token, salt=EMAIL_CHANGE_SALT, max_age=token_max_age())
    except signing.SignatureExpired:
        raise EmailChangeError("expired_token", "انتهت صلاحية الرابط. اطلب رابطًا جديدًا.") from None
    except signing.BadSignature:
        raise EmailChangeError("invalid_token", "الرابط غير صالح.") from None
    if not isinstance(payload, dict):
        raise EmailChangeError("invalid_token", "الرابط غير صالح.")
    uid = payload.get("uid")
    new_email = normalize_email(payload.get("email"))
    nonce = payload.get("nonce") or ""
    if not uid or not new_email or not nonce:
        raise EmailChangeError("invalid_token", "الرابط غير صالح.")

    reason = ""
    with transaction.atomic():
        user = User.objects.select_for_update().filter(pk=uid).first()
        if user is None or not user.is_active:
            reason = "unknown_user"
        else:
            reason = _reject_reason(user, new_email, nonce)
            if not reason:
                previous = user.email
                user.email = user.pending_email
                user.email_verified = True
                user.pending_email = ""
                user.pending_email_token_hash = ""
                user.pending_email_requested_at = None
                user.save(
                    update_fields=[
                        "email",
                        "email_verified",
                        "pending_email",
                        "pending_email_token_hash",
                        "pending_email_requested_at",
                    ]
                )
                _audit(
                    user,
                    actor=user,
                    event="email_change_confirmed",
                    details={"from": previous, "to": user.email},
                )

    if reason == "unknown_user":
        raise EmailChangeError("invalid_token", "الرابط غير صالح.")
    if reason:
        # الرفض داخل معاملة مستقلة: السجل لا يتراجع مع الاستثناء.
        _audit(
            user,
            actor=user,
            event="email_change_rejected",
            details={"reason": reason, "to": new_email, "pending": user.pending_email or ""},
        )
        messages = {
            "no_pending": "لا يوجد تغيير بريد معلّق لهذا الحساب — ربما تأكّد من قبل.",
            "email_mismatch": "الرابط لا يخص البريد المعلّق الحالي — اطلب رابطًا جديدًا.",
            "stale_token": "الرابط غير صالح أو استُخدم من قبل — اطلب رابطًا جديدًا.",
        }
        raise EmailChangeError(reason, messages.get(reason, "الرابط غير صالح."))
    return user


def cancel_pending_email(user, *, actor=None) -> str:
    """يلغي تغيير البريد المعلّق (مدير النظام). يعيد البريد الملغى."""
    with transaction.atomic():
        locked = User.objects.select_for_update().filter(pk=user.pk).first()
        if locked is None:
            raise EmailChangeError("unknown_user", "المستخدم غير موجود.")
        cancelled = locked.pending_email
        if not cancelled:
            raise EmailChangeError("no_pending", "لا يوجد تغيير بريد معلّق لهذا المستخدم.")
        locked.pending_email = ""
        locked.pending_email_token_hash = ""
        locked.pending_email_requested_at = None
        locked.save(update_fields=["pending_email", "pending_email_token_hash", "pending_email_requested_at"])
        _audit(
            locked,
            actor=actor,
            event="email_change_cancelled",
            details={
                "cancelled_email": cancelled,
                "active_email": locked.email,
                "actor_id": getattr(actor, "pk", None),
                "actor_username": getattr(actor, "username", ""),
            },
        )
    return cancelled
