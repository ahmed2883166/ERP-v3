"""واجهات سجل التدقيق — قراءة فقط (لا إنشاء ولا تعديل ولا حذف)."""

from rest_framework import viewsets

from core.permissions import CompanyScopedMixin

from .models import AuditLog
from .serializers import AuditLogSerializer


class AuditLogViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user", "company")
    serializer_class = AuditLogSerializer
    permission_map = {
        "list": ("audit", "view"),
        "retrieve": ("audit", "view"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        user_id = params.get("user")
        if user_id:
            qs = qs.filter(user_id=user_id)
        action = params.get("action")
        if action:
            qs = qs.filter(action=action)
        resource_type = params.get("resource_type")
        if resource_type:
            qs = qs.filter(resource_type=resource_type)
        object_id = params.get("object_id")
        if object_id:
            qs = qs.filter(object_id=object_id)
        date_from = params.get("date_from")
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        date_to = params.get("date_to")
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)
        return qs
