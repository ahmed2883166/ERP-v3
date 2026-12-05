from rest_framework import viewsets

from core.permissions import CompanyScopedMixin

from .models import Driver, Shipment, Trip, Vehicle
from .serializers import (
    DriverSerializer,
    ShipmentSerializer,
    TripSerializer,
    VehicleSerializer,
)

READ = ("logistics", "view")
EDIT = {
    "list": READ,
    "retrieve": READ,
    "create": ("logistics", "create"),
    "update": ("logistics", "edit"),
    "partial_update": ("logistics", "edit"),
    "destroy": ("logistics", "delete"),
}


class VehicleViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Vehicle.objects.all()
    serializer_class = VehicleSerializer
    permission_map = EDIT


class DriverViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Driver.objects.all()
    serializer_class = DriverSerializer
    permission_map = EDIT


class ShipmentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Shipment.objects.select_related("customer").all()
    serializer_class = ShipmentSerializer
    permission_map = EDIT


class TripViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Trip.objects.select_related("vehicle", "driver").all()
    serializer_class = TripSerializer
    permission_map = EDIT
