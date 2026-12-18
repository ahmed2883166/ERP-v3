"""واجهات البريد: سجل الرسائل (قراءة فقط) + إرسال رسالة اختبار."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from audit.services import log_action
from core.permissions import CompanyScopedMixin, can_view_all_branches

from .models import EmailLog
from .serializers import EmailLogSerializer
from .services import send_notification_email

READ = ("notifications", "view")
MANAGE = ("notifications", "manage")


class TestEmailThrottle(SimpleRateThrottle):
    """حدّ إرسال بريد الاختبار لكل شركة: كان مفتوحًا لأي عنوان بلا حد."""

    scope = "notification_test_email"

    def get_cache_key(self, request, view):
        company_id = getattr(getattr(request, "user", None), "company_id", None)
        ident = f"company:{company_id}" if company_id else self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class EmailLogViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = EmailLog.objects.all()
    serializer_class = EmailLogSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "send_test": MANAGE,
    }

    def _assert_company_level_surface(self):
        """سجل البريد سطح على مستوى الشركة — لا يُدار من مستخدم مقيّد بفرع.

        السجل بلا حقل فرع (رسائل لعملاء وموردين من كل الفروع)، فمدير فرع
        يقرأه كان يرى بريد كل الشركة؛ وإرسال الاختبار يرسل باسم الشركة من
        أي فرع. حتى يبقى للسجل فرع، السطح لمدير الشركة (صلاحية كل الفروع).

        TODO(L-011): لما ياخد `EmailLog` حقل `branch`، يتحول الحارس إلى
        تصفية فرع بدل «مدير الشركة بس».
        """
        company = self.get_company()
        if company is None:
            return
        if can_view_all_branches(self.request.user, company):
            return
        raise PermissionDenied(
            "سجل البريد وإرسال رسالة اختبار سطح على مستوى الشركة — يطّلع عليه مدير الشركة (صلاحية كل الفروع)."
        )

    def initial(self, request, *args, **kwargs):
        """الحارس في نقطة دخول واحدة: أي إجراء جديد (تصدير لاحقًا) لا يفلت منه."""
        super().initial(request, *args, **kwargs)
        self._assert_company_level_surface()

    def get_queryset(self):
        return super().get_queryset()

    def get_throttles(self):
        if self.action == "send_test":
            return [TestEmailThrottle()]
        return super().get_throttles()

    @action(detail=False, methods=["post"], url_path="send-test")
    def send_test(self, request):
        """إرسال رسالة اختبار إلى بريد يحدده المدير (للتأكد من SMTP)."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        to = (request.data.get("to") or "").strip()
        try:
            validate_email(to)
        except DjangoValidationError:
            return Response({"detail": "أدخل بريدًا إلكترونيًا صحيحًا."}, status=status.HTTP_400_BAD_REQUEST)
        sent = send_notification_email(
            company=company,
            to=to,
            subject="رسالة اختبار — ERP-v3",
            body="هذه رسالة اختبار من نظام ERP-v3. إعدادات البريد تعمل.",
            event="test",
        )
        if not sent:
            return Response(
                {"detail": "تعذّر إرسال الرسالة — راجع إعدادات SMTP وسجل البريد."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        # إرسال لبريد يحدده المستخدم حدث إداري: يُسجَّل بمن أرسله وإلى من.
        log_action(
            user=request.user,
            company=company,
            action="send",
            resource_type="notification_test_email",
            object_id=company.pk,
            label=f"بريد اختبار إلى {to}",
            details={"to": to},
        )
        return Response({"detail": "أُرسلت رسالة الاختبار."})
