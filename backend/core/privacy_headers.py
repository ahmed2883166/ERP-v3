"""ترويسات خصوصية لمسارات الحساب الحساسة (استعادة كلمة المرور، تغيير البريد).

الردود على هذه المسارات قد تحمل جلسة استعادة أو رسالة عن بريد المستخدم،
فلا يجوز تخزينها في أي وسيط، ولا يجوز أن يتسرّب عنوانها إلى موقع آخر عبر
Referer. الترويسات تُضبط على كل رد (نجاحًا وفشلًا) لا على الإعدادات العامة
وحدها، حتى تبقى مع أي نشر لا يمر على SecurityMiddleware.
"""

from functools import wraps

from django.conf import settings

NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
    "Referrer-Policy": "no-referrer",
}


def no_store(view):
    """يمنع التخزين المؤقت، ويقطع تسريب العنوان عبر Referer."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        response = view(*args, **kwargs)
        for name, value in NO_STORE_HEADERS.items():
            response[name] = value
        return response

    return wrapper


# سياسة CSP تُرسل في وضع Report-Only أولًا: لا تمنع شيئًا، لكنها تكشف في
# وحدة تحكم المتصفح كل مورد لا يطابقها قبل أن نفعّلها. الواجهة تُبنى بـVite
# وتُقدَّم من Caddy لا من Django، فالترويسة هنا تحمي ردود الـAPI؛ ملف HTML
# للواجهة يحتاج الترويسة نفسها من Caddy (انظر ملاحظة النشر في التقرير).
# 'unsafe-inline' في الأنماط فقط لأن React يضبط style المباشر على العناصر.
CSP_REPORT_ONLY_POLICY = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "media-src 'self' blob:"
)


class ContentSecurityPolicyReportOnlyMiddleware:
    """يضيف Content-Security-Policy-Report-Only على كل رد.

    الوضع Report-Only لا يحجب أي مورد؛ الغرض جمع المخالفات أسبوعًا قبل
    التحويل إلى Content-Security-Policy المُلزم. يُعطَّل بـCSP_REPORT_ONLY=false.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(settings, "CSP_REPORT_ONLY_ENABLED", True):
            response["Content-Security-Policy-Report-Only"] = CSP_REPORT_ONLY_POLICY
        return response
