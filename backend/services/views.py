from rest_framework import viewsets

from core.permissions import CompanyScopedMixin

from .models import ServiceContract, ServiceOrder
from .serializers import ServiceContractSerializer, ServiceOrderSerializer

READ = ("services", "view")


class ServiceContractViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ServiceContract.objects.select_related("customer").all()
    serializer_class = ServiceContractSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("services", "create"),
        "update": ("services", "edit"),
        "partial_update": ("services", "edit"),
        "destroy": ("services", "delete"),
    }


class ServiceOrderViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ServiceOrder.objects.select_related("customer", "contract").all()
    serializer_class = ServiceOrderSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("services", "create"),
        "update": ("services", "edit"),
        "partial_update": ("services", "edit"),
        "destroy": ("services", "delete"),
    }
