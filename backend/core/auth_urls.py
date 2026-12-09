from django.urls import path
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.response import Response

from .email_change_views import change_email, confirm_email_change_view
from .password_reset import exchange_reset_token, forgot_password, reset_password
from .serializers import UserSerializer
from .views import change_password, me, update_theme


class LoginWithUserView(ObtainAuthToken):
    """تسجيل الدخول: التوكن وبيانات المستخدم معًا كما تتوقع الواجهة."""

    def post(self, request, *args, **kwargs):
        serializer = self.serializer_class(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        token, _ = Token.objects.get_or_create(user=user)
        return Response({"token": token.key, "user": UserSerializer(user).data})


urlpatterns = [
    path("login/", LoginWithUserView.as_view(), name="login"),
    path("me/", me, name="me"),
    path("change-password/", change_password, name="change-password"),
    path("theme/", update_theme, name="theme"),
    path("forgot-password/", forgot_password, name="forgot-password"),
    # الرمز لا يعيش في العنوان: الصفحة تصرفه بجلسة استعادة قصيرة.
    path("reset-session/", exchange_reset_token, name="reset-session"),
    path("reset-password/", reset_password, name="reset-password"),
    # تغيير البريد: طلب من صاحب الحساب، وتأكيد من رابط الرسالة.
    path("change-email/", change_email, name="change-email"),
    path("confirm-email-change/", confirm_email_change_view, name="confirm-email-change"),
]
