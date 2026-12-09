"""حجب الرموز الحساسة من سجلات السيرفر قبل كتابتها.

الرموز لم تعد تسافر في عنوان الصفحة: رابط البريد يحملها في جزء
fragment (بعد #) فلا يصل إلى السيرفر أصلًا، والصفحة تصرفها لجلسة قصيرة
تُرسل في جسم الطلب. لكن روابط قديمة (‎?token=‎) أو عنوان ألصقه أحدهم في
شريط المتصفح قد يصل إلى سجل الطلبات، وترويسة المصادقة قد تُسجَّل في خطأ.
هذا الفلتر يمحو قيمة أي رمز أو كلمة مرور من نص الرسالة قبل كتابتها.
"""

import logging
import re

# اسم=قيمة داخل مسار أو جسم: token=... / reset_session=... / password=...
_PARAM_RE = re.compile(
    r"(?i)\b(token|reset_token|reset_session|password|new_password|current_password|secret|api_key)=([^&\s\"'<>]+)"
)
# ترويسة مصادقة مسجَّلة في نص خطأ.
_AUTH_RE = re.compile(r"(?i)\b(authorization:\s*(?:token|bearer)\s+)(\S+)")


def redact(message: str) -> str:
    """نسخة الرسالة بعد محو قيم الرموز وكلمات المرور."""
    message = _PARAM_RE.sub(lambda m: f"{m.group(1)}=***", message)
    message = _AUTH_RE.sub(lambda m: f"{m.group(1)}***", message)
    return message


class RedactSecretsFilter(logging.Filter):
    """فلتر تسجيل: يحجب الرموز من نص الرسالة دون إسقاط السطر نفسه."""

    def filter(self, record):
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 — رسالة غير قابلة للتنسيق: لا نكسر التسجيل
            return True
        redacted = redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True
