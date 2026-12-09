"""مصادقة تفرض تغيير كلمة المرور المؤقتة قبل أي استخدام للنظام.

المستخدم الذي وضع له المدير كلمة مرور مؤقتة (must_change_password) يُرفض
بـ403 على كل مسار، عدا تغيير كلمة المرور والخروج و/auth/me/ (قراءة بياناته
فقط، لتعرف الواجهة أن عليها عرض شاشة التغيير بعد إعادة تحميل الصفحة).
الفرض هنا — في طبقة المصادقة — لا في كلاس صلاحية، لأن كثيرًا من الـViews
تستبدل permission_classes فكان كلاس الصلاحية سيُتجاوز.

وعمر الرمز يُفرض هنا أيضًا (SEC-05): رمز أقدم من AUTH_TOKEN_TTL_DAYS
يُرفض بـ401 ويُحذف، فلا يبقى رمز مسروق صالحًا للأبد.
"""

from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from .tokens import is_expired

ALLOWED_PATH_SUFFIXES = ("/auth/change-password/", "/auth/logout/", "/auth/me/")
PASSWORD_CHANGE_REQUIRED_CODE = "password_change_required"
TOKEN_EXPIRED_CODE = "token_expired"


def _enforce(request, result):
    if result is None:
        return None
    user = result[0]
    if getattr(user, "must_change_password", False) and not request.path.endswith(ALLOWED_PATH_SUFFIXES):
        raise PermissionDenied(
            "كلمة المرور الحالية مؤقتة. غيّرها أولًا من شاشة تغيير كلمة المرور قبل استخدام النظام.",
            code=PASSWORD_CHANGE_REQUIRED_CODE,
        )
    return result


class PasswordChangeAwareTokenAuthentication(TokenAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        token = result[1]
        if is_expired(token):
            # لا حذف هنا: DRF يعلّم معاملة الطلب (ATOMIC_REQUESTS) بالتراجع
            # عند أي APIException، فحذف الصف الآن يُلغى ولا يبقى. الصف
            # المنتهي يبقى خامدًا (كل طلب به يُرفض) ويستبدله issue_token
            # عند أول دخول جديد — فلا كتابة على قاعدة البيانات في مسار
            # الطلبات المرفوضة أصلًا.
            raise AuthenticationFailed(
                "انتهت صلاحية الجلسة. سجّل الدخول من جديد.",
                code=TOKEN_EXPIRED_CODE,
            )
        return _enforce(request, result)


class PasswordChangeAwareSessionAuthentication(SessionAuthentication):
    def authenticate(self, request):
        return _enforce(request, super().authenticate(request))
