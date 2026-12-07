"""إرسال البريد الإلكتروني — نقطة الإرسال الوحيدة في النظام.

كل رسالة تُسجَّل في EmailLog بنجاحها أو فشلها. فشل الإرسال لا يرفع
استثناء أبدًا (يُسجَّل FAILED ويُعاد False) حتى لا يكسر الإرسال
إجراءً تجاريًا (اعتماد فاتورة مثلًا). الإرسال من داخل خدمات ذرية
يجب أن يكون عبر transaction.on_commit حتى لا تُرسَل رسالة عن
عملية تراجعت قاعدة بياناتها.
"""

from django.conf import settings
from django.core.mail import send_mail

from .models import EmailLog


def send_notification_email(*, company, to, subject, body, event="", related_type="", related_id=None) -> bool:
    """أرسل رسالة وسجّلها. يُعيد True إن أُرسلت، وFalse إن فشلت.

    لا يرفع استثناءً أبدًا — حتى فشل كتابة السجل نفسه يُبتلَع،
    لأن الإشعار ثانوي ولا يجوز أن يكسر الإجراء الذي استدعاه
    (اعتماد فاتورة مثلًا)، سواء كان الاستدعاء من on_commit أو مباشرًا.
    """
    to = (to or "").strip()
    if not to:
        return False
    try:
        log = EmailLog.objects.create(
            company=company,
            to=to,
            subject=subject,
            event=event,
            related_type=related_type,
            related_id=str(related_id or ""),
            status=EmailLog.Status.PENDING,
        )
    except Exception:
        return False
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to], fail_silently=False)
    except Exception as exc:  # noqa: BLE001 — أي فشل بريد يُسجَّل ولا يكسر الإجراء
        log.status = EmailLog.Status.FAILED
        log.error = str(exc)[:500]
        log.save(update_fields=["status", "error"])
        return False
    log.status = EmailLog.Status.SENT
    log.save(update_fields=["status"])
    return True
