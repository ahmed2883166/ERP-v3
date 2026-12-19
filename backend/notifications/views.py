"""واجهات البريد: سجل الرسائل (قراءة فقط) + إرسال رسالة اختبار."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from audit.services import log_action
from core.permissions import CompanyScopedMixin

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

    def _assert_company_wide(self):
        """سجل البريد سطح إداري على الشركة كلها لا على فرع.

        `EmailLog` بلا حقل فرع، فدور مقيّد بفرع كان يقرأ بريد كل الفروع
        ويرسل اختبار SMTP باسم الشركة من داخل فرعه — نطاق يتجاوز فرعه في
        بيانات لا يملكها. نفس قاعدة سياسة الخصم: دور عام (بلا فرع) فقط.
        """
        from rest_framework.exceptions import PermissionDenied

        from permissions.services import permission_is_company_wide

        company = self.get_company()
        if company is None:
            return
        if not permission_is_company_wide(self.request.user, company, "notifications", "view"):
            raise PermissionDenied(
                "سجل البريد على مستوى الشركة كلها — يحتاج صلاحية notifications:view من دور عام (بلا فرع)."
            )

    def list(self, request, *args, **kwargs):
        self._assert_company_wide()
        return super().list(request, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        self._assert_company_wide()
        return super().retrieve(request, *args, **kwargs)

    def get_throttles(self):
        if self.action == "send_test":
            return [TestEmailThrottle()]
        return super().get_throttles()

    @action(detail=False, methods=["post"], url_path="send-test")
    def send_test(self, request):
        """إرسال رسالة اختبار إلى بريد يحدده المدير (للتأكد من SMTP)."""
        self._assert_company_wide()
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
