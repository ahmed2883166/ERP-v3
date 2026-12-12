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
        _mark(log, EmailLog.Status.FAILED, str(exc)[:500])
        return False
    # حفظ حالة SENT بعد نجاح الإرسال كان بره try: فشل الحفظ (قفل/انقطاع
    # قاعدة بيانات) كان يرفع استثناء ويتراجع اعتماد المستند الذي استدعى
    # الإشعار — والرسالة أُرسلت فعلًا. الفشل هنا يُبتلَع أيضًا.
    _mark(log, EmailLog.Status.SENT, "")
    return True


def _mark(log, status_value, error):
    """تحديث حالة السجل بلا رفع استثناء (الإشعار ثانوي)."""
    try:
        log.status = status_value
        log.error = error
        log.save(update_fields=["status", "error"])
    except Exception:  # noqa: BLE001 — سجل الإشعار لا يكسر الإجراء المستدعي
        pass
