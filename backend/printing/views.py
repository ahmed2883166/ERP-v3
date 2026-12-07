"""واجهات قوالب الطباعة: القوالب المتاحة + إعدادات الشركة."""

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.permissions import CompanyScopedMixin

from .models import PrintTemplateSetting
from .serializers import PrintTemplateSettingSerializer
from .services import (
    all_settings,
    available_templates,
    doc_type_labels,
    set_template,
)

READ = ("printing", "view")
MANAGE = ("printing", "manage")


class PrintTemplateSettingViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = PrintTemplateSetting.objects.order_by("pk")
    serializer_class = PrintTemplateSettingSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "templates": READ,
        "doc_types": READ,
        "set_all": MANAGE,
    }

    @action(detail=False, methods=["get"])
    def templates(self, request):
        """القوالب المتاحة + إعدادات الشركة الحالية لكل نوع مستند."""
        company = self.get_company()
        return Response(
            {
                "templates": available_templates(),
                "doc_types": doc_type_labels(),
                "settings": all_settings(company) if company else {},
            }
        )

    @action(detail=False, methods=["get"])
    def doc_types(self, request):
        return Response({"doc_types": doc_type_labels()})

    @action(detail=False, methods=["post"], url_path="set-all")
    def set_all(self, request):
        """حفظ عدة إعدادات دفعة واحدة: {doc_type: template}."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        settings_in = request.data.get("settings") or {}
        if not isinstance(settings_in, dict):
            return Response(
                {"detail": "أرسل settings ككائن {نوع المستند: القالب}."}, status=status.HTTP_400_BAD_REQUEST
            )
        saved = {}
        try:
            for doc_type, template in settings_in.items():
                saved[doc_type] = set_template(company, doc_type, template).template
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"settings": saved})
