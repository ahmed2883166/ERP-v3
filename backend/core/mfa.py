"""المصادقة الثنائية (TOTP) — المحرّك وخدمة التسجيل والتحقق.

الاختيار: TOTP (RFC 6238) بالـstdlib وحده (hmac/hashlib/base64/secrets).
لا مكتبة تحقق خارجية: الخوارزمية قصيرة ومعروفة، وكل تطبيقات المصادقة
(Google Authenticator، Authy، Microsoft Authenticator) تفهمها. المكسب
أن مسار الدخول نفسه لا يعتمد إلا على ما هو مثبَّت أصلًا. المكتبة الوحيدة
المضافة (`qrcode`) تُستخدم لعرض صورة QR عند التسجيل فقط، ولا تدخل مسار
التحقق.

ما يُخزَّن وكيف:
- سر الجهاز: مشفَّر (Fernet عبر EncryptedCharField) — لا نص صريح، فمن قرأ
  قاعدة البيانات لا يستطيع توليد أكواد صالحة.
- رموز الاسترجاع: بصمة HMAC-SHA256 بمفتاح مشتق من SECRET_KEY — لا تُستعاد
  ولا تُخزَّن كنص، وتُعرض للمستخدم مرة واحدة.
- تحدّي الدخول: بصمة SHA-256 لرمز عشوائي، صالح MFA_CHALLENGE_TTL_SECONDS
  (٥ دقائق)، محدود المحاولات، ويُحرق بعد أول استخدام ناجح.

الحمايات:
- نافذة ±خطوة واحدة (±٣٠ ثانية) لتحمّل انحراف ساعة الجهاز.
- كل كود يُقبل مرة واحدة: العدّاد المستخدم محفوظ على الجهاز (منع replay)،
  فلا يصلح كود شاهده أحد على الشاشة لاحقًا.
- المحاولات الفاشلة تُحتسب في عدّاد حظر الدخول نفسه (login_security)،
  فيسري الحظر المتصاعد على كلمة المرور والكود معًا.
- كل حدث (تسجيل، نجاح، فشل، استرجاع، تعطيل) يُسجَّل في سجل التدقيق.
"""

import base64
import hashlib
import logging
import hmac
import io
import secrets
import struct
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from audit.services import log_action

from . import login_security
from .models import MfaChallenge, MfaDevice, MfaRecoveryCode, User

DIGITS = 6
STEP_SECONDS = 30
WINDOW_STEPS = 1  # ± خطوة واحدة
CHALLENGE_TTL_SECONDS = 300
CHALLENGE_MAX_ATTEMPTS = 5
RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_LENGTH = 10  # ١٠ محارف من أبجدية base32 = ٥٠ بت تقريبًا
ENROLLMENT_TOKEN_SALT = "erp-v3-mfa-enrollment"
ENROLLMENT_TOKEN_MAX_AGE = 900
ISSUER = "ERP-v3"
RESOURCE_TYPE = "mfa"

# أبجدية بلا محارف متشابهة (0/O, 1/I/L) — الرمز يُنسخ بيد المستخدم.
_RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


class MfaError(Exception):
    """خطأ مصادقة ثنائية يُترجم في الواجهة إلى 400/403 برسالة عربية."""

    def __init__(self, message, *, code="mfa_error", status=400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


# --------------------------------------------------------------------------
# محرّك TOTP (RFC 6238 / RFC 4226)
# --------------------------------------------------------------------------


def generate_secret(length=20) -> str:
    """سر عشوائي بصيغة base32 بلا حشو — الصيغة التي تطلبها تطبيقات المصادقة."""
    return base64.b32encode(secrets.token_bytes(length)).decode("ascii").rstrip("=")


def _key_bytes(secret: str) -> bytes:
    padded = secret.strip().replace(" ", "").upper()
    padded += "=" * (-len(padded) % 8)
    return base64.b32decode(padded, casefold=True)


def hotp(secret: str, counter: int, digits: int = DIGITS) -> str:
    """كود HOTP لعدّاد معيّن (أساس TOTP)."""
    digest = hmac.new(_key_bytes(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    chunk = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(chunk % (10**digits)).zfill(digits)


def _counter_at(at=None, step=STEP_SECONDS) -> int:
    moment = at or timezone.now()
    return int(moment.timestamp()) // step


def totp(secret: str, at=None, step=STEP_SECONDS, digits: int = DIGITS) -> str:
    """كود TOTP للحظة معيّنة (الآن افتراضيًا) — يُستخدم في الاختبارات أيضًا."""
    return hotp(secret, _counter_at(at, step), digits)


def build_otpauth_uri(secret: str, username: str, issuer: str = ISSUER) -> str:
    """رابط otpauth:// الذي يقرأه تطبيق المصادقة أو يُدخل يدويًا."""
    from urllib.parse import quote, urlencode

    label = quote(f"{issuer}:{username}", safe=":")
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def qr_svg(uri: str) -> str:
    """صورة QR (SVG) للرابط — تُعرض في صفحة التسجيل وحدها."""
    import qrcode
    import qrcode.image.svg

    image = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")


# --------------------------------------------------------------------------
# الحالة
# --------------------------------------------------------------------------


def is_enrolled(user) -> bool:
    """هل للمستخدم جهاز مؤكد؟ (المصادقة الثانية مفروضة عليه عند الدخول)."""
    if user is None or not getattr(user, "pk", None):
        return False
    return MfaDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()


def enrollment_required(user) -> bool:
    """الإلزام: المشرف العام (is_superuser) بلا جهاز مؤكد.

    أدمن الشركة (role=admin) ليس مشرفًا عامًا — الإلزام عليه اختياري
    بقرار المالك، والمشرف العام هو من يملك صلاحيات النظام كله.

    L-014 — قرار المالك (٢٤ ديسمبر ٢٠٢٦): **الاختياري مقصود، مش عيب.**
    المالك بيركّب البرنامج عند العميل بنفسه، وإجبار مالك الشركة على
    تطبيق مصادقة أول دخول = مكالمة دعم أول يوم وممكن يمنع التسليم.
    لو عميل طلب الإلزام لاحقًا يُضاف مفتاح للشركة وقتها. لا تُغيَّر هذه
    الدالة بلا قرار مالك جديد صريح.
    """
    return bool(user is not None and getattr(user, "is_superuser", False) and not is_enrolled(user))


def recovery_codes_left(user) -> int:
    if user is None or not getattr(user, "pk", None):
        return 0
    return MfaRecoveryCode.objects.filter(user=user, used_at__isnull=True).count()


def _audit(event, *, user, request=None, extra=None):
    details = {"event": event}
    details.update(extra or {})
    try:
        log_action(
            user=user,
            company=getattr(user, "company", None),
            action="update",
            resource_type=RESOURCE_TYPE,
            object_id=getattr(user, "pk", None),
            label=event,
            details=details,
        )
    except Exception:  # pragma: no cover - فشل التدقيق لا يعطّل الدخول
        import logging

        logging.getLogger(__name__).exception("تعذّر تسجيل حدث مصادقة ثنائية %s", event)


# --------------------------------------------------------------------------
# التسجيل
# --------------------------------------------------------------------------


def start_enrollment(user, name=""):
    """يبدأ تسجيل جهاز: سر جديد + QR + المفتاح اليدوي.

    الجهاز الجديد معلَّق (confirmed_at فارغ) فلا يفرض مصادقة ثانية حتى
    يؤكَّد بكود صحيح — من بدأ التسجيل ثم أغلق الصفحة لا يُقفل حسابه.
    الأجهزة المعلَّقة السابقة تُحذف: تسجيل واحد نشط في كل مرة.
    """
    if is_enrolled(user):
        raise MfaError(
            "المصادقة الثنائية مفعّلة بالفعل لهذا الحساب. عطّلها أولًا (كلمة المرور + كود الجهاز) قبل تسجيل جهاز جديد.",
            code="already_enrolled",
            status=409,
        )
    MfaDevice.objects.filter(user=user, confirmed_at__isnull=True).delete()
    secret = generate_secret()
    device = MfaDevice.objects.create(user=user, name=(name or "")[:64], secret=secret)
    uri = build_otpauth_uri(secret, user.username)
    return {
        "device": device,
        "secret": secret,
        "otpauth_uri": uri,
        "qr_svg": qr_svg(uri),
    }


def _check_code(device, code) -> bool:
    """يتحقق من الكود داخل نافذة ±خطوة، ويمنع إعادة استخدام كود مستهلك."""
    candidate = str(code or "").strip().replace(" ", "")
    if len(candidate) != DIGITS or not candidate.isdigit():
        return False
    secret = device.secret
    now_counter = _counter_at()
    matched = None
    for offset in range(-WINDOW_STEPS, WINDOW_STEPS + 1):
        if hmac.compare_digest(hotp(secret, now_counter + offset), candidate):
            matched = now_counter + offset
            break
    if matched is None:
        return False
    with transaction.atomic():
        locked = MfaDevice.objects.select_for_update().get(pk=device.pk)
        if locked.last_counter is not None and matched <= locked.last_counter:
            return False  # كود مستهلك (replay) أو أقدم من آخر كود مقبول
        locked.last_counter = matched
        locked.last_used_at = timezone.now()
        locked.save(update_fields=["last_counter", "last_used_at"])
    device.last_counter = matched
    device.last_used_at = locked.last_used_at
    return True


def confirm_enrollment(user, code):
    """يؤكد الجهاز المعلَّق ويصدر رموز الاسترجاع (تُعرض مرة واحدة)."""
    device = MfaDevice.objects.filter(user=user, confirmed_at__isnull=True).order_by("-created_at").first()
    if device is None:
        raise MfaError(
            "لا يوجد تسجيل جهاز قيد التنفيذ. ابدأ التسجيل من جديد لعرض المفتاح ورمز QR.",
            code="no_pending_device",
        )
    if not _check_code(device, code):
        _audit("mfa_enrollment_code_rejected", user=user, extra={"device_id": device.pk})
        raise MfaError("الكود غير صحيح. تأكد من الوقت في جهازك ثم أدخل الكود الحالي من التطبيق.", code="bad_code")
    device.confirmed_at = timezone.now()
    device.save(update_fields=["confirmed_at"])
    codes = _issue_recovery_codes(user)
    _audit("mfa_enrolled", user=user, extra={"device_id": device.pk})
    return device, codes


def _normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def _recovery_digest(code: str) -> str:
    key = f"erp-v3-recovery:{settings.SECRET_KEY}".encode()
    return hmac.new(key, _normalize_recovery_code(code).encode(), hashlib.sha256).hexdigest()


def _issue_recovery_codes(user):
    """يحذف الرموز القديمة ويصدر مجموعة جديدة؛ يرجع النصوص (مرة واحدة فقط)."""
    with transaction.atomic():
        MfaRecoveryCode.objects.filter(user=user).delete()
        rows, plaintext = [], []
        for _ in range(RECOVERY_CODE_COUNT):
            raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
            plaintext.append(f"{raw[:5]}-{raw[5:]}")
            rows.append(MfaRecoveryCode(user=user, code_hash=_recovery_digest(raw)))
        MfaRecoveryCode.objects.bulk_create(rows)
    return plaintext


def _assert_not_throttled(user, ip=""):
    """حد محاولات على مسارات المصادقة الثنائية الحساسة (تعطيل/استرجاع).

    كانت هذه المسارات تفحص الكود بلا أي عدّاد: تخمين لا نهائي على كود
    الجهاز أو كلمة المرور من داخل جلسة مسروقة. العدّاد هو نفسه عدّاد
    الدخول (login_security) فيسري الحظر المتصاعد عليها كلها.
    """
    from core import login_security

    remaining = login_security.check_locked(user.username, ip)
    if remaining:
        raise MfaError(
            "محاولات كثيرة خاطئة. انتظر قليلًا ثم حاول مرة أخرى.",
            code="too_many_attempts",
            status=429,
        )


def _record_failed_attempt(user, ip=""):
    from core import login_security

    try:
        login_security.record_failure(user.username, ip, user=user)
    except Exception:  # pragma: no cover - فشل العدّاد لا يفتح ثغرة
        logging.getLogger(__name__).exception("تعذّر تسجيل محاولة مصادقة ثنائية فاشلة")


def _record_success(user, ip=""):
    from core import login_security

    try:
        login_security.record_success(user, user.username, ip)
    except Exception:  # pragma: no cover - نجاح لا يُفشله عدّاد
        logging.getLogger(__name__).exception("تعذّر تسجيل نجاح مصادقة ثنائية")


def regenerate_recovery_codes(user, password, code, ip=""):
    """إصدار مجموعة رموز استرجاع جديدة — بكلمة المرور وكود الجهاز معًا."""
    _assert_not_throttled(user, ip)
    if not user.check_password(password or ""):
        _record_failed_attempt(user, ip)
        raise MfaError("كلمة المرور غير صحيحة.", code="bad_password", status=403)
    device = MfaDevice.objects.filter(user=user, confirmed_at__isnull=False).first()
    if device is None:
        raise MfaError("المصادقة الثنائية غير مفعّلة على هذا الحساب.", code="not_enrolled")
    if not _check_code(device, code):
        _record_failed_attempt(user, ip)
        _audit("mfa_recovery_regenerate_rejected", user=user)
        raise MfaError("كود الجهاز غير صحيح.", code="bad_code")
    _record_success(user)
    codes = _issue_recovery_codes(user)
    _audit("mfa_recovery_codes_regenerated", user=user)
    return codes


def disable_mfa(user, password, code, ip=""):
    """تعطيل المصادقة الثنائية: كلمة المرور + كود الجهاز الحالي.

    الإلزام على المشرف العام لا يُخترق هنا: تعطيل جهازه يُعيده إلى حالة
    «بلا جهاز» فيُطلب منه التسجيل عند الدخول التالي — لا يدخل بلا مصادقة
    ثانية. الطريق الوحيد للخروج الكامل هو أمر الإدارة (mfa_reset).
    """
    _assert_not_throttled(user, ip)
    if not user.check_password(password or ""):
        _record_failed_attempt(user, ip)
        raise MfaError("كلمة المرور غير صحيحة.", code="bad_password", status=403)
    device = MfaDevice.objects.filter(user=user, confirmed_at__isnull=False).first()
    if device is None:
        raise MfaError("المصادقة الثنائية غير مفعّلة على هذا الحساب.", code="not_enrolled")
    if not _check_code(device, code):
        _record_failed_attempt(user, ip)
        _audit("mfa_disable_rejected", user=user)
        raise MfaError("كود الجهاز غير صحيح.", code="bad_code")
    with transaction.atomic():
        MfaDevice.objects.filter(user=user).delete()
        MfaRecoveryCode.objects.filter(user=user).delete()
        MfaChallenge.objects.filter(user=user, consumed_at__isnull=True).update(consumed_at=timezone.now())
    _record_success(user)
    _audit("mfa_disabled", user=user)
    return True


def reset_mfa(user, actor_note=""):
    """تعطيل إداري (أمر الإدارة) — لا يطلب كلمة مرور ولا كودًا.

    يحتاج وصولًا لسطر أوامر الخادم، فهو طريق الإنقاذ عند فقدان الجهاز
    ورموز الاسترجاع معًا.
    """
    with transaction.atomic():
        removed = MfaDevice.objects.filter(user=user).delete()[0]
        MfaRecoveryCode.objects.filter(user=user).delete()
        MfaChallenge.objects.filter(user=user, consumed_at__isnull=True).update(consumed_at=timezone.now())
    _audit("mfa_reset_by_admin", user=user, extra={"devices_removed": removed, "note": actor_note})
    return removed


# --------------------------------------------------------------------------
# تحدّي الدخول
# --------------------------------------------------------------------------


def _challenge_digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def create_challenge(user, ip=""):
    """تحدٍّ مؤقت بعد صحة كلمة المرور — يُستهلك بكود صحيح أو ٥ محاولات."""
    raw = secrets.token_urlsafe(32)
    now = timezone.now()
    # تحدٍّ واحد صالح لكل مستخدم: إنشاء تحدٍّ جديد يُبطل ما قبله، فلا تبقى
    # تحديات قديمة صالحة لكل منها خمس محاولات تُخمَّن بأكواد.
    MfaChallenge.objects.filter(user=user, consumed_at__isnull=True).update(consumed_at=now)
    # تنظيف تحديات منتهية لنفس المستخدم حتى لا يتراكم الجدول.
    MfaChallenge.objects.filter(user=user, expires_at__lt=now).delete()
    challenge = MfaChallenge.objects.create(
        user=user,
        token_hash=_challenge_digest(raw),
        expires_at=now + timedelta(seconds=CHALLENGE_TTL_SECONDS),
        ip=(ip or "")[:64],
    )
    return challenge, raw


def _active_challenge(raw):
    if not raw:
        raise MfaError("تحدّي الدخول مفقود. سجّل الدخول من جديد.", code="challenge_missing", status=401)
    challenge = MfaChallenge.objects.filter(token_hash=_challenge_digest(str(raw))).first()
    now = timezone.now()
    if challenge is None:
        raise MfaError("تحدّي الدخول غير صالح. سجّل الدخول من جديد.", code="challenge_invalid", status=401)
    if challenge.consumed_at is not None:
        raise MfaError("انتهى هذا التحدّي. سجّل الدخول من جديد.", code="challenge_used", status=401)
    if challenge.expires_at <= now:
        raise MfaError("انتهت مهلة إدخال الكود. سجّل الدخول من جديد.", code="challenge_expired", status=401)
    return challenge


def _consume_challenge(challenge):
    """إغلاق التحدي تحديثًا شرطيًا: فائز واحد فقط عند التزامن.

    قراءة consumed_at ثم حفظها تسمح لطلبين متزامنين بالمرور من الفحص
    قبل أن يستهلك أحدهما التحدي، فتُفتح جلستان من تحدٍّ واحد. الشرط
    في التحديث نفسه يجعل الثاني يرى صفر صفوف.
    """
    return (
        MfaChallenge.objects.filter(pk=challenge.pk, consumed_at__isnull=True).update(consumed_at=timezone.now()) == 1
    )


def _register_failed_attempt(challenge):
    """يحسب المحاولة الفاشلة على التحدي وعلى عدّاد حظر الدخول.

    الزيادة ذرّية في القاعدة (F) لا في الذاكرة: نسختان من التحدي في طلبين
    متوازيين كانتا تقرآن attempts نفسها ثم تكتبانها، فطلبات متزامنة بنفس
    challenge_token تتجاوز حد CHALLENGE_MAX_ATTEMPTS بدل أن تستهلكه.
    """
    with transaction.atomic():
        MfaChallenge.objects.filter(pk=challenge.pk, consumed_at__isnull=True).update(attempts=F("attempts") + 1)
        challenge.refresh_from_db(fields=["attempts", "consumed_at"])
        if challenge.attempts >= CHALLENGE_MAX_ATTEMPTS and challenge.consumed_at is None:
            now = timezone.now()
            if MfaChallenge.objects.filter(pk=challenge.pk, consumed_at__isnull=True).update(consumed_at=now):
                challenge.consumed_at = now
    try:
        login_security.record_failure(challenge.user.username, challenge.ip, user=challenge.user)
    except Exception:  # pragma: no cover - فشل العدّاد لا يفتح ثغرة
        import logging

        logging.getLogger(__name__).exception("تعذّر تسجيل محاولة كود فاشلة")
    return challenge.attempts


def verify_challenge(challenge_token, code):
    """الخطوة الثانية للدخول: كود TOTP صحيح → المستخدم."""
    challenge = _active_challenge(challenge_token)
    # حساب محظور (بكلمة مرور أو بأكواد) لا يُفحص كوده أصلًا، كما في مسار
    # الدخول: الحظر واحد للحساب والـIP، والخطوة الثانية لم تكن تفحصه.
    _assert_not_throttled(challenge.user, challenge.ip)
    device = MfaDevice.objects.filter(user=challenge.user, confirmed_at__isnull=False).first()
    if device is None:
        challenge.consumed_at = timezone.now()
        challenge.save(update_fields=["consumed_at"])
        raise MfaError("المصادقة الثنائية غير مفعّلة على هذا الحساب. سجّل الدخول من جديد.", code="not_enrolled")
    if not _check_code(device, code):
        attempts = _register_failed_attempt(challenge)
        _audit("mfa_code_rejected", user=challenge.user, extra={"attempts": attempts})
        if attempts >= CHALLENGE_MAX_ATTEMPTS:
            raise MfaError("محاولات كثيرة بكود خاطئ. سجّل الدخول من جديد.", code="too_many_attempts", status=429)
        raise MfaError("الكود غير صحيح. أدخل الكود الحالي من تطبيق المصادقة.", code="bad_code")
    if not _consume_challenge(challenge):
        raise MfaError("انتهى هذا التحدّي. سجّل الدخول من جديد.", code="challenge_used", status=401)
    _audit("mfa_login_verified", user=challenge.user, extra={"device_id": device.pk})
    return challenge.user


def use_recovery_code(challenge_token, code):
    """بديل الكود عند فقدان الجهاز: رمز استرجاع لمرة واحدة."""
    challenge = _active_challenge(challenge_token)
    _assert_not_throttled(challenge.user, challenge.ip)
    normalized = _normalize_recovery_code(code)
    if len(normalized) != RECOVERY_CODE_LENGTH:
        _register_failed_attempt(challenge)
        raise MfaError("رمز الاسترجاع غير صحيح.", code="bad_recovery_code")
    row = MfaRecoveryCode.objects.filter(user=challenge.user, code_hash=_recovery_digest(normalized)).first()
    if row is None or row.used_at is not None:
        attempts = _register_failed_attempt(challenge)
        _audit("mfa_recovery_rejected", user=challenge.user, extra={"attempts": attempts})
        raise MfaError("رمز الاسترجاع غير صحيح أو مستخدم من قبل.", code="bad_recovery_code")
    with transaction.atomic():
        updated = MfaRecoveryCode.objects.filter(pk=row.pk, used_at__isnull=True).update(used_at=timezone.now())
        if not updated:
            _register_failed_attempt(challenge)
            raise MfaError("رمز الاسترجاع غير صحيح أو مستخدم من قبل.", code="bad_recovery_code")
        # استهلاك التحدي شرطيًا داخل نفس المعاملة: طلبان برمزين مختلفين
        # لا يفتحان جلستين من تحدٍّ واحد، وفشل الاستهلاك يرجّع الرمز
        # فلا يُحرق رمز استرجاع في محاولة خاسرة.
        if not _consume_challenge(challenge):
            raise MfaError("انتهى هذا التحدّي. سجّل الدخول من جديد.", code="challenge_used", status=401)
    _audit(
        "mfa_recovery_used",
        user=challenge.user,
        extra={"remaining": recovery_codes_left(challenge.user)},
    )
    return challenge.user


# --------------------------------------------------------------------------
# رمز التسجيل (للمشرف العام الملزَم بالتسجيل قبل أي استخدام للنظام)
# --------------------------------------------------------------------------


def _enrollment_signer():
    return signing.TimestampSigner(salt=ENROLLMENT_TOKEN_SALT)


def enrollment_token(user) -> str:
    """رمز موقَّع قصير العمر يسمح بالتسجيل وحده — ليس رمز جلسة.

    لا يُصدر للمشرف العام الملزَم رمز API قبل تسجيل جهازه، فهذا الرمز
    يفتح مساري setup/enable فقط ولا يعمل على بقية الـAPI.
    """
    return _enrollment_signer().sign(str(user.pk))


def user_from_enrollment_token(raw):
    if not raw:
        return None
    try:
        pk = _enrollment_signer().unsign(str(raw), max_age=ENROLLMENT_TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None
    return User.objects.filter(pk=pk).first()
