"""واجهات مراكز التكلفة — CRUD بسيط تحت صلاحيات الموديول."""

from rest_framework import status, viewsets
from rest_framework.filters import SearchFilter
from rest_framework.response import Response

from accounting.models import JournalLine
from audit.mixins import AuditLogMixin
from core.permissions import CompanyScopedMixin, CompanyWideWriteMixin

from .models import CostCenter
from .serializers import CostCenterSerializer


class CostCenterViewSet(AuditLogMixin, CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """مراكز التكلفة بُعد تحليلي للشركة كلها (بلا حقل فرع) — الكتابة بصلاحية كل الفروع."""

    settings_action = "تعديل مراكز التكلفة"
    # بُعد تحليلي يغيّر تقارير المصروفات: كل تغيير عليه حدث تدقيق (16 ديسمبر، ٦/٩).
    audit_resource_type = "cost_center"
    audit_fields = ("code", "name", "is_active")
    audit_label_field = "name"
    queryset = CostCenter.objects.select_related("company")
    serializer_class = CostCenterSerializer
    filter_backends = [SearchFilter]
    search_fields = ["code", "name"]
    permission_map = {
        "list": ("cost_centers", "view"),
        "retrieve": ("cost_centers", "view"),
        "create": ("cost_centers", "create"),
        "update": ("cost_centers", "edit"),
        "partial_update": ("cost_centers", "edit"),
        "destroy": ("cost_centers", "delete"),
    }

    def get_queryset(self):
        qs = super().get_queryset()
        active = self.request.query_params.get("is_active")
        if active in ("true", "false"):
            qs = qs.filter(is_active=(active == "true"))
        return qs

    def destroy(self, request, *args, **kwargs):
        """حذف مركز تكلفة — مرفوض إن كان مستخدمًا في سطر قيد.

        الحذف يترك سطور القيود التاريخية بلا مركز (SET_NULL)، فيتغيّر
        تقرير المصروفات التحليلية لسنة سابقة بصمت وبلا أثر — وهو نفس
        رقم لا يمكن استرجاعه بعد الحذف. فالمسار الصحيح للخروج من
        الاستخدام هو التعطيل (is_active=false): يوقف الإسناد الجديد
        ويُبقي التاريخ كما هو.
        """
        instance = self.get_object()
        self.assert_company_wide_write("حذف مراكز التكلفة")
        if JournalLine.objects.filter(cost_center=instance).exists():
            return Response(
                {
                    "detail": (
                        "لا يمكن حذف مركز تكلفة مستخدم في سطور قيود — "
                        "عطّله (إيقاف) بدل حذفه ليبقى تقرير الفترات السابقة كما هو."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)
