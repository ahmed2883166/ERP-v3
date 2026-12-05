from django.urls import path
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.response import Response

from .serializers import UserSerializer
from .views import me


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
]
