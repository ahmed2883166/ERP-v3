"""واجهات المقاولات — CRUD أساسي (المرحلة 1)."""
from rest_framework import viewsets

from core.permissions import CompanyScopedMixin

from .models import BOQItem, Contract, ProgressBilling, Project, Subcontractor
from .serializers import (
    BOQItemSerializer,
    ContractSerializer,
    ProgressBillingSerializer,
    ProjectSerializer,
    SubcontractorSerializer,
)


READ = ("contracting", "view")
EDIT = {
    "list": READ, "retrieve": READ,
    "create": ("contracting", "create"),
    "update": ("contracting", "edit"), "partial_update": ("contracting", "edit"),
    "destroy": ("contracting", "delete"),
}


class ProjectViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Project.objects.select_related("client", "company")
    serializer_class = ProjectSerializer
    permission_map = EDIT


class ContractViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Contract.objects.select_related("project", "company")
    serializer_class = ContractSerializer
    permission_map = EDIT


class BOQItemViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = BOQItem.objects.select_related("project", "company")
    serializer_class = BOQItemSerializer
    permission_map = EDIT


class SubcontractorViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Subcontractor.objects.select_related("company")
    serializer_class = SubcontractorSerializer
    permission_map = EDIT


class ProgressBillingViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ProgressBilling.objects.select_related("project", "contract", "company")
    serializer_class = ProgressBillingSerializer
    permission_map = EDIT
