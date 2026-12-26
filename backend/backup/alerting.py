"""تنبيهات النسخ الاحتياطي خارج الشاشة — بريد SMTP و/أو webhook.

التنبيهات في اللوحة تُحسب عند القراءة، فمن لا يفتح اللوحة لا يعرف أن
النسخ توقفت. هذا الملف يوصل التنبيه إلى مكان يراه صاحبه:

  - SMTP لكل شركة (خادم/منفذ/مستخدم/كلمة سر مشفّرة/مرسل/مستلم).
  - webhook عام (JSON + توقيع HMAC اختياري).
كلاهما معطّل افتراضيًا، والإرسال لا يكسر النسخة أبدًا.

ثلاث قواعد عملية:
  - **منع التكرار**: نفس التنبيه (الشركة + النوع) لا يُرسل مرتين داخل
    نافذة `BACKUP_ALERT_DEDUPE_HOURS` (24 ساعة افتراضيًا) — بدونه يصل
    نفس التنبيه كل ساعة مع كل تشغيل مجدول.
  - **إعادة محاولة**: فشل الإرسال يُعاد حتى `BACKUP_ALERT_MAX_ATTEMPTS`
    بفاصل متزايد، ثم يتوقف ويُسجَّل الخطأ (ولا يظل يقصف الخادم).
  - **تسجيل الفشل**: كل محاولة تُسجَّل في `BackupAlertDelivery` (وفي سجل
    البريد `EmailLog` للبريد)، فيعرف المدير أن الإشعار نفسه معطّل.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request

from django.conf import settings as django_settings
from django.core.mail import EmailMessage, get_connection
from django.utils import timezone

from .models import BackupAlertDelivery, BackupSettings

logger = logging.getLogger(__name__)

BACKUP_ALERT_KINDS = (
    "backup_failed",
    "backup_secondary_failed",
    "backup_remote_failed",
    "backup_scheduler_overdue",
    "backup_stale",
    # مجلد النسخ جوه مجلد البرنامج، وتجربة الاستعادة اللي وقفت/فشلت:
    # التنبيه بيطلع من لوحة التنبيهات، واللستة دي هي اللي بتمرره
    # للبريد/webhook — من غيرها يشوفه اللي يفتح اللوحة بس.
    "backup_dir_inside_program",
    "backup_restore_trial_missing",
)
STALE_DAYS = 7
DEDUPE_HOURS = int(getattr(django_settings, "BACKUP_ALERT_DEDUPE_HOURS", 24) or 24)
RETRY_MINUTES = int(getattr(django_settings, "BACKUP_ALERT_RETRY_MINUTES", 30) or 30)
MAX_ATTEMPTS = int(getattr(django_settings, "BACKUP_ALERT_MAX_ATTEMPTS", 3) or 3)


class NotifyError(Exception):
    """فشل إرسال إشعار — الرسالة بالعربية وتُسجَّل كما هي."""


# ---------------------------------------------------------------------------
# جمع التنبيهات
# ---------------------------------------------------------------------------


def collect_backup_alerts(company) -> list[dict]:
    """تنبيهات النسخ الحالية لشركة — نفس ما تراه اللوحة، وأضيف عليها القدم.

    «آخر نسخة أقدم من 7 أيام» ليس فشلًا مسجّلًا (الجدول قد يكون معطّلًا
    أصلًا)، لذلك يُحسب هنا: جدول مفعّل بلا نجاح منذ أسبوع = نسخ متوقفة.
    """
    from alerts.services import collect_alerts

    alerts = [alert for alert in collect_alerts(company).get("alerts", []) if alert.get("kind") in BACKUP_ALERT_KINDS]
    kinds = {alert["kind"] for alert in alerts}
    # تنبيه «النسخة قديمة» مستقل عن «المجدول متأخر»: الأول عن عمر النسخة،
    # والثاني عن عدم تشغيل المجدول. يُستثنى فقط وجود فشل مسجّل (أخصّ منه).
    if "backup_failed" not in kinds:
        from .models import BackupSchedule

        last_success = (
            BackupSchedule.objects.filter(company=company, is_active=True)
            .order_by("-last_success_at")
            .values_list("last_success_at", flat=True)
            .first()
        )
        cutoff = timezone.now() - datetime.timedelta(days=STALE_DAYS)
        if last_success is None:
            if BackupSchedule.objects.filter(company=company, is_active=True).exists():
                alerts.append(
                    {
                        "kind": "backup_stale",
                        "severity": "danger",
                        "title": "لا توجد أي نسخة احتياطية ناجحة",
                        "detail": "الجدول مفعّل ولم تُسجَّل نسخة ناجحة واحدة — راجع صفحة النسخ الاحتياطي.",
                        "link": "/backup",
                        "amount": None,
                    }
                )
        elif last_success < cutoff:
            alerts.append(
                {
                    "kind": "backup_stale",
                    "severity": "danger",
                    "title": "آخر نسخة احتياطية أقدم من ٧ أيام",
                    "detail": f"آخر نسخة ناجحة {timezone.localtime(last_success):%Y-%m-%d %H:%M} — النسخ متوقفة.",
                    "link": "/backup",
                    "amount": None,
                }
            )
    return alerts


# ---------------------------------------------------------------------------
# الإرسال
# ---------------------------------------------------------------------------


def _smtp_configured(settings_obj) -> bool:
    return bool(
        settings_obj
        and settings_obj.notify_enabled
        and settings_obj.smtp_enabled
        and settings_obj.smtp_host.strip()
        and settings_obj.notify_to.strip()
    )


def _webhook_configured(settings_obj) -> bool:
    return bool(
        settings_obj
        and settings_obj.notify_enabled
        and settings_obj.webhook_enabled
        and settings_obj.webhook_url.strip()
    )


def _recipients(settings_obj) -> list[str]:
    return [part.strip() for part in (settings_obj.notify_to or "").replace(";", ",").split(",") if part.strip()]


def _send_email(settings_obj, *, subject: str, body: str) -> None:
    """يرسل بريدًا بإعدادات الشركة نفسها (لا بإعدادات السيرفر العامة)."""
    recipients = _recipients(settings_obj)
    if not recipients:
        raise NotifyError("لا يوجد بريد مستلم مضبوط.")
    port = settings_obj.smtp_port or (465 if not settings_obj.smtp_use_tls else 587)
    connection = get_connection(
        backend="django.core.mail.backends.smtp.EmailBackend",
        host=settings_obj.smtp_host.strip(),
        port=port,
        username=settings_obj.smtp_user.strip() or None,
        password=settings_obj.smtp_password or None,
        use_tls=bool(settings_obj.smtp_use_tls),
        use_ssl=bool(port == 465),
        timeout=30,
        fail_silently=False,
    )
    sender = (settings_obj.smtp_from or "").strip() or django_settings.DEFAULT_FROM_EMAIL
    message = EmailMessage(subject, body, sender, recipients, connection=connection)
    message.send(fail_silently=False)
    _log_email(settings_obj, recipients, subject, body)


def _log_email(settings_obj, recipients, subject, body) -> None:
    """سجل البريد — فشل الكتابة لا يُسقط الإرسال الناجح."""
    try:
        from notifications.models import EmailLog

        for recipient in recipients:
            EmailLog.objects.create(
                company=settings_obj.company,
                to=recipient,
                subject=subject[:255],
                event="backup_alert",
                related_type="backup_alert",
                status=EmailLog.Status.SENT,
            )
    except Exception:  # noqa: BLE001 — السجل ثانوي
        logger.warning("تعذّر تسجيل تنبيه البريد في EmailLog")


def _send_webhook(settings_obj, payload: dict) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "ERP-v3-backup-alerts"}
    secret = (settings_obj.webhook_secret or "").strip()
    if secret:
        headers["X-ERP-Signature"] = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    request = urllib.request.Request(settings_obj.webhook_url.strip(), data=raw, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if response.status >= 300:
                raise NotifyError(f"رفض webhook الطلب ({response.status}).")
    except urllib.error.HTTPError as exc:
        raise NotifyError(f"رفض webhook الطلب ({exc.code}).") from None
    except urllib.error.URLError as exc:
        raise NotifyError(f"تعذّر الوصول إلى webhook: {exc.reason}") from None


def _channels(settings_obj) -> list[str]:
    channels = []
    if _smtp_configured(settings_obj):
        channels.append("email")
    if _webhook_configured(settings_obj):
        channels.append("webhook")
    return channels


def _deliver(settings_obj, alert: dict) -> tuple[bool, str, str]:
    """يرسل تنبيهًا واحدًا على كل قناة مضبوطة. يعيد (نجاح, قنوات, خطأ)."""
    channels = _channels(settings_obj)
    if not channels:
        return False, "", "لا توجد قناة إشعار مضبوطة (SMTP أو webhook)."
    subject = f"[ERP-v3] {alert.get('title') or alert.get('kind')}"
    body = "\n".join(
        [
            alert.get("title") or "",
            alert.get("detail") or "",
            f"الشركة: {settings_obj.company}",
            f"الوقت: {timezone.localtime():%Y-%m-%d %H:%M}",
            "الرابط: /backup",
        ]
    )
    payload = {
        "kind": alert.get("kind"),
        "severity": alert.get("severity"),
        "title": alert.get("title"),
        "detail": alert.get("detail"),
        "company_id": settings_obj.company_id,
        "at": timezone.now().isoformat(),
    }
    errors = []
    delivered = []
    if "email" in channels:
        try:
            _send_email(settings_obj, subject=subject, body=body)
            delivered.append("email")
        except Exception as exc:  # noqa: BLE001 — فشل قناة لا يمنع الأخرى
            errors.append(f"SMTP: {exc}")
    if "webhook" in channels:
        try:
            _send_webhook(settings_obj, payload)
            delivered.append("webhook")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"webhook: {exc}")
    ok = bool(delivered) and not errors
    return ok, ",".join(delivered), " | ".join(errors)


# ---------------------------------------------------------------------------
# التوزيع مع منع التكرار وإعادة المحاولة
# ---------------------------------------------------------------------------


def _dedupe_key(company_id: int, kind: str) -> str:
    return f"{company_id}:{kind}"


def dispatch(company=None, *, now=None) -> dict:
    """يرسل تنبيهات النسخ المستحقة لشركة (أو لكل الشركات).

    لا يرفع استثناءً: فشل الإرسال يُسجَّل ويُعاد لاحقًا. يعيد ملخصًا
    {sent, skipped, failed, retried}.
    """
    now = now or timezone.now()
    summary = {"sent": 0, "skipped": 0, "failed": 0, "companies": 0, "errors": []}
    query = BackupSettings.objects.filter(notify_enabled=True).select_related("company")
    if company is not None:
        query = query.filter(company=company)
    for settings_obj in query:
        if not _channels(settings_obj):
            continue
        summary["companies"] += 1
        try:
            alerts = collect_backup_alerts(settings_obj.company)
        except Exception as exc:  # noqa: BLE001 — حساب التنبيه لا يكسر النسخ
            summary["errors"].append(f"{settings_obj.company}: {exc}")
            continue
        for alert in alerts:
            key = _dedupe_key(settings_obj.company_id, alert["kind"])
            last = (
                BackupAlertDelivery.objects.filter(company_id=settings_obj.company_id, dedupe_key=key)
                .order_by("-last_at")
                .first()
            )
            if last is not None:
                if last.status == BackupAlertDelivery.STATUS_SENT:
                    if last.sent_at and (now - last.sent_at) < datetime.timedelta(hours=DEDUPE_HOURS):
                        summary["skipped"] += 1
                        continue
                elif last.status == BackupAlertDelivery.STATUS_FAILED:
                    exhausted = last.attempts >= MAX_ATTEMPTS
                    if exhausted and last.last_at and (now - last.last_at) < datetime.timedelta(hours=DEDUPE_HOURS):
                        summary["skipped"] += 1
                        continue
                    if last.next_retry_at and now < last.next_retry_at:
                        summary["skipped"] += 1
                        continue
            delivery = last or BackupAlertDelivery(
                company_id=settings_obj.company_id,
                dedupe_key=key,
                kind=alert["kind"],
            )
            delivery.kind = alert["kind"]
            delivery.title = (alert.get("title") or "")[:255]
            delivery.detail = alert.get("detail") or ""
            delivery.attempts = (delivery.attempts or 0) + 1
            ok, channels, error = _deliver(settings_obj, alert)
            delivery.channels = channels
            delivery.status = BackupAlertDelivery.STATUS_SENT if ok else BackupAlertDelivery.STATUS_FAILED
            delivery.error = error
            delivery.sent_at = now if ok else delivery.sent_at
            delivery.next_retry_at = None if ok else now + datetime.timedelta(minutes=RETRY_MINUTES * delivery.attempts)
            delivery.save()
            if ok:
                summary["sent"] += 1
                if delivery.attempts > 1:
                    summary["retried"] = summary.get("retried", 0) + 1
            else:
                summary["failed"] += 1
                summary["errors"].append(f"{settings_obj.company} — {alert['kind']}: {error}")
        settings_obj.last_notify_status = "OK" if summary["failed"] == 0 else "FAILED"
        settings_obj.last_notify_error = (summary["errors"][-1] if summary["errors"] else "")[:2000]
        settings_obj.last_notify_at = now
        settings_obj.save(update_fields=["last_notify_status", "last_notify_error", "last_notify_at", "updated_at"])
    return summary


def send_test(settings_obj) -> dict:
    """«جرّب الإشعار»: يرسل تنبيهًا تجريبيًا على القنوات المضبوطة فورًا.

    لا يمر بمنع التكرار (اختبار صريح يريده المستخدم الآن)، ويُسجَّل كسجل
    إرسال مستقل بنوع `test` حتى لا يحجب التنبيه الحقيقي بعده.
    """
    alert = {
        "kind": "test",
        "severity": "info",
        "title": "رسالة اختبار من النسخ الاحتياطي",
        "detail": "إن وصلتك هذه الرسالة فقناة الإشعار تعمل.",
        "link": "/backup",
    }
    ok, channels, error = _deliver(settings_obj, alert)
    BackupAlertDelivery.objects.create(
        company_id=settings_obj.company_id,
        kind="test",
        dedupe_key=f"{settings_obj.company_id}:test:{timezone.now().timestamp()}",
        status=BackupAlertDelivery.STATUS_SENT if ok else BackupAlertDelivery.STATUS_FAILED,
        channels=channels,
        title=alert["title"],
        detail=alert["detail"],
        attempts=1,
        error=error,
        sent_at=timezone.now() if ok else None,
    )
    settings_obj.last_notify_status = "OK" if ok else "FAILED"
    settings_obj.last_notify_error = error[:2000]
    settings_obj.last_notify_at = timezone.now()
    settings_obj.save(update_fields=["last_notify_status", "last_notify_error", "last_notify_at", "updated_at"])
    return {"ok": ok, "channels": channels, "error": error}


def notify_payload(settings_obj) -> dict:
    """ملخص إعدادات الإشعار للشاشة — بلا أي سر (كلمة السر تُذكر كـ«مضبوطة» فقط)."""
    if settings_obj is None:
        return {
            "enabled": False,
            "smtp_enabled": False,
            "smtp_host": "",
            "smtp_port": None,
            "smtp_user": "",
            "smtp_password_set": False,
            "smtp_use_tls": True,
            "smtp_from": "",
            "to": "",
            "webhook_enabled": False,
            "webhook_url": "",
            "webhook_secret_set": False,
            "last_status": "",
            "last_error": "",
            "last_at": None,
        }
    return {
        "enabled": bool(settings_obj.notify_enabled),
        "smtp_enabled": bool(settings_obj.smtp_enabled),
        "smtp_host": settings_obj.smtp_host,
        "smtp_port": settings_obj.smtp_port,
        "smtp_user": settings_obj.smtp_user,
        "smtp_password_set": bool(settings_obj.smtp_password),
        "smtp_use_tls": bool(settings_obj.smtp_use_tls),
        "smtp_from": settings_obj.smtp_from,
        "to": settings_obj.notify_to,
        "webhook_enabled": bool(settings_obj.webhook_enabled),
        "webhook_url": settings_obj.webhook_url,
        "webhook_secret_set": bool(settings_obj.webhook_secret),
        "last_status": settings_obj.last_notify_status,
        "last_error": settings_obj.last_notify_error,
        "last_at": settings_obj.last_notify_at.isoformat() if settings_obj.last_notify_at else None,
    }
