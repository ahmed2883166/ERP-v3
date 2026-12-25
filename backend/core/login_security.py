"""حماية مسار الدخول: حد محاولات فاشلة لكل حساب ولكل IP، وحظر مؤقت متصاعد.

مقايضة معروفة ومقبولة: حظر الحساب يعني أن مهاجمًا يعرف اسم مستخدم يستطيع
إبقاءه محظورًا بتكرار المحاولات الفاشلة. التخفيف: الحظر مؤقت دائمًا (سقف
ساعة للحساب)، ومتصاعد لا دائم، وإعادة تعيين كلمة المرور بالبريد
(reset_password) ترفع حظر الحساب، وكل ذلك مسجَّل في سجل التدقيق.

القواعد (كلها قابلة للضبط عبر settings، والقيم الافتراضية أدناه):
- LOGIN_ACCOUNT_MAX_FAILURES (5)  فشل خلال LOGIN_FAILURE_WINDOW_SECONDS (900)
  على الحساب نفسه يُحظر الحساب.
- LOGIN_IP_MAX_FAILURES (20)      فشل من IP واحد (أكبر لأن مكتبًا قد يشارك IP).
- مدة الحظر تتصاعد مع تكرار الحظر: LOGIN_ACCOUNT_LOCK_SECONDS (5د ← 15د ← 1س)
  وLOGIN_IP_LOCK_SECONDS (5د ← 15د ← 1س ← 6س). السقف نهائي: لا حظر دائم،
  فلا يستطيع مهاجم قفل مستخدم شرعي للأبد.
- يعود مستوى الحظر للصفر بعد LOGIN_LEVEL_RESET_SECONDS (24س) بلا فشل،
  وبنجاح الدخول على الحساب (لا على الـIP: حتى لا يصفّر مهاجم عدّاده بدخول
  ناجح بحسابه هو).
- أثناء الحظر لا تُفحص كلمة المرور أصلًا (حتى الصحيحة تُرفض بـ429)، فلا
  يُكشف صحة التخمين.
- الأحداث تُسجَّل في سجل التدقيق (resource_type="login_security").
"""

import hashlib
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from audit.services import log_action

from .models import LoginThrottle, RateLimitCounter

logger = logging.getLogger(__name__)

RESOURCE_TYPE = "login_security"


def _cfg(name, default):
    return getattr(settings, name, default)


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_username(username):
    return (username or "").strip().lower()[:150]


def _keys(username, ip):
    return [
        (LoginThrottle.Scope.ACCOUNT, _digest(f"account:{normalize_username(username)}")),
        (LoginThrottle.Scope.IP, _digest(f"ip:{ip or 'unknown'}")),
    ]


def _limit(scope):
    if scope == LoginThrottle.Scope.ACCOUNT:
        return _cfg("LOGIN_ACCOUNT_MAX_FAILURES", 5), list(_cfg("LOGIN_ACCOUNT_LOCK_SECONDS", (300, 900, 3600)))
    return _cfg("LOGIN_IP_MAX_FAILURES", 20), list(_cfg("LOGIN_IP_LOCK_SECONDS", (300, 900, 3600, 21600)))


def _audit(event, *, user=None, username="", ip="", extra=None):
    details = {"event": event, "username_attempted": normalize_username(username), "ip": ip or ""}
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
    except Exception:
        # فشل التدقيق لا يجب أن يعطّل الدخول ولا أن يحجب الحظر نفسه.
        logger.exception("تعذّر تسجيل حدث أمان الدخول %s", event)


def check_locked(username, ip):
    """أقصى ثواني متبقية من حظر الحساب أو الـIP؛ 0 إن لم يكن محظورًا."""
    now = timezone.now()
    remaining = 0
    for scope, key in _keys(username, ip):
        row = LoginThrottle.objects.filter(scope=scope, key=key, locked_until__gt=now).first()
        if row:
            remaining = max(remaining, int((row.locked_until - now).total_seconds()) + 1)
    return remaining


def reserve_attempt(username, ip):
    """يحجز محاولة على عدّاد الحساب قبل فحص كلمة المرور.

    العيب: الفحص كان قراءةً فقط، فطلبات متوازية على الحساب نفسه تمر كلها
    قبل أن يسجّل أيها فشله — ١٢ طلبًا متوازيًا تُفحص فيها ١٢ كلمة مرور
    وحد المحاولات ٥. الحجز يزيد العدّاد ذريًّا تحت قفل الصف قبل الفحص،
    فالمحاولة الزائدة عن الحد تُرفض ولو لم ينتهِ أي طلب آخر بعد.

    نطاق الحساب وحده: عدّاد الـIP يبقى على الفشل، لأن مكتبًا يشارك IP
    واحدًا فحسابُ كل محاولةٍ عليه يحظر المكتب كله بلا فشل واحد.

    يرجع ثواني الانتظار إن رُفضت المحاولة، أو 0 إن مُنحت.
    """
    now = timezone.now()
    window = timedelta(seconds=_cfg("LOGIN_FAILURE_WINDOW_SECONDS", 900))
    max_failures, durations = _limit(LoginThrottle.Scope.ACCOUNT)
    scope, key = _keys(username, ip)[0]
    with transaction.atomic():
        row, _ = LoginThrottle.objects.select_for_update().get_or_create(scope=scope, key=key)
        if row.last_failure_at and now - row.last_failure_at > window:
            row.failures = 0
        row.failures += 1
        row.last_failure_at = now
        over = row.failures > max_failures
        row.save()
    if not over:
        return 0
    return int(durations[0])


def release_reserved(username, ip):
    """يرجّع حجز المحاولة الذي أخذه reserve_attempt بعد صحة كلمة المرور.

    الدخول بكلمة مرور صحيحة ثم المرور لخطوة ثانية (MFA) ليس محاولة فاشلة؛
    بلا الإرجاع كان كل فتح للصفحة يزيد عدّاد الفشل، فخمس محاولات صحيحة
    تحظر الحساب 429 قبل أن يكمل صاحبه المصادقة الثانية. لا يُصفَّر العدّاد
    ولا يُخفَّض مستوى الحظر: يُنقص حجز هذه المحاولة وحدها.
    """
    now = timezone.now()
    window = timedelta(seconds=_cfg("LOGIN_FAILURE_WINDOW_SECONDS", 900))
    scope, key = _keys(username, ip)[0]
    with transaction.atomic():
        row = LoginThrottle.objects.select_for_update().filter(scope=scope, key=key).first()
        if row is None or not row.failures:
            return
        if row.last_failure_at and now - row.last_failure_at > window:
            return
        row.failures = max(0, row.failures - 1)
        row.save(update_fields=["failures"])


def record_failure(username, ip, user=None, reserved=False):
    """يسجّل محاولة فاشلة؛ يحظر عند تجاوز الحد. يرجع قائمة النطاقات المحظورة الآن.

    reserved=True: المحاولة حُجزت في reserve_attempt قبل فحص كلمة المرور،
    فلا تُحسب مرتين؛ يُقيَّم الحظر على العدّاد المحجوز نفسه.
    """
    now = timezone.now()
    window = timedelta(seconds=_cfg("LOGIN_FAILURE_WINDOW_SECONDS", 900))
    reset_after = timedelta(seconds=_cfg("LOGIN_LEVEL_RESET_SECONDS", 86400))
    newly_locked = []
    for scope, key in _keys(username, ip):
        max_failures, durations = _limit(scope)
        already_counted = reserved and scope == LoginThrottle.Scope.ACCOUNT
        with transaction.atomic():
            row, _ = LoginThrottle.objects.select_for_update().get_or_create(scope=scope, key=key)
            if row.last_failure_at and now - row.last_failure_at > window:
                row.failures = 0
            if row.last_failure_at and now - row.last_failure_at > reset_after:
                row.lock_level = 0
            if not already_counted:
                row.failures += 1
            row.last_failure_at = now
            if row.failures >= max_failures:
                seconds = durations[min(row.lock_level, len(durations) - 1)]
                row.locked_until = now + timedelta(seconds=seconds)
                row.lock_level += 1
                row.failures = 0
                newly_locked.append((scope, seconds, row.lock_level))
            row.save()
    _audit("login_failed", user=user, username=username, ip=ip)
    for scope, seconds, level in newly_locked:
        _audit(
            "login_locked",
            user=user,
            username=username,
            ip=ip,
            extra={"scope": str(scope), "lock_seconds": seconds, "lock_level": level},
        )
    return [s for s, _, _ in newly_locked]


def record_blocked_attempt(username, ip, remaining):
    _audit("login_blocked_attempt", username=username, ip=ip, extra={"retry_after_seconds": remaining})


def record_success(user, username, ip, reserved=False):
    """نجاح الدخول: يصفّر عدّاد الحساب، ويسجّل النجاح المشبوه (بعد فشل متكرر).

    reserved=True: المحاولة الحالية محجوزة في العدّاد قبل الفحص، فلا تُحسب
    فشلًا سابقًا في تقدير «النجاح بعد فشل متكرر».
    """
    now = timezone.now()
    window = timedelta(seconds=_cfg("LOGIN_FAILURE_WINDOW_SECONDS", 900))
    suspicious_after = _cfg("LOGIN_SUSPICIOUS_SUCCESS_FAILURES", 3)
    account_scope, account_key = _keys(username, ip)[0]
    with transaction.atomic():
        row = LoginThrottle.objects.select_for_update().filter(scope=account_scope, key=account_key).first()
        prior = 0
        if row:
            if row.last_failure_at and now - row.last_failure_at <= window:
                prior = max(0, row.failures - (1 if reserved else 0))
            row.failures = 0
            row.lock_level = 0
            row.locked_until = None
            row.save()
    if prior >= suspicious_after:
        _audit(
            "login_success_after_failures",
            user=user,
            username=username,
            ip=ip,
            extra={"prior_failures": prior},
        )


def clear_account(username):
    """بعد إعادة تعيين كلمة المرور بالبريد: يرفع حظر الحساب (لا الـIP)."""
    scope, key = _keys(username, "")[0]
    LoginThrottle.objects.filter(scope=scope, key=key).delete()


def hit_rate_limit(key, limit, window_seconds):
    """يزيد عدّاد حد المعدل العام ويرجع True عند تجاوز الحد. يرفع عند فشل المخزن.

    الفشل يُرفع ولا يُبتلع: المستدعي مسؤول عن الرفض الصريح (fail-closed).
    """
    now = timezone.now()
    digest = _digest(f"rate:{key}")
    with transaction.atomic():
        row, _ = RateLimitCounter.objects.select_for_update().get_or_create(
            key=digest, defaults={"count": 0, "window_started_at": now}
        )
        if now - row.window_started_at > timedelta(seconds=window_seconds):
            row.count = 0
            row.window_started_at = now
        row.count += 1
        row.save(update_fields=["count", "window_started_at"])
        return row.count > limit
