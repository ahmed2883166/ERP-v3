"""ترويسات خصوصية لمسارات الحساب الحساسة (استعادة كلمة المرور، تغيير البريد).

الردود على هذه المسارات قد تحمل جلسة استعادة أو رسالة عن بريد المستخدم،
فلا يجوز تخزينها في أي وسيط، ولا يجوز أن يتسرّب عنوانها إلى موقع آخر عبر
Referer. الترويسات تُضبط على كل رد (نجاحًا وفشلًا) لا على الإعدادات العامة
وحدها، حتى تبقى مع أي نشر لا يمر على SecurityMiddleware.
"""

from functools import wraps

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
