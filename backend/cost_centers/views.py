"""واجهات مراكز التكلفة — CRUD بسيط تحت صلاحيات الموديول."""
from rest_framework import viewsets

from core.permissions import CompanyScopedMixin

from .models import CostCenter
from .serializers import CostCenterSerializer


class CostCenterViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = CostCenter.objects.select_related("company")
    serializer_class = CostCenterSerializer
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
