from rest_framework import viewsets

from core.permissions import CompanyScopedMixin

from .models import Appointment, Patient, Visit
from .serializers import AppointmentSerializer, PatientSerializer, VisitSerializer

READ = ("medical", "view")
EDIT = {
    "list": READ, "retrieve": READ,
    "create": ("medical", "create"),
    "update": ("medical", "edit"), "partial_update": ("medical", "edit"),
    "destroy": ("medical", "delete"),
}


class PatientViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Patient.objects.all()
    serializer_class = PatientSerializer
    permission_map = EDIT


class AppointmentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Appointment.objects.select_related("patient").all()
    serializer_class = AppointmentSerializer
    permission_map = EDIT


class VisitViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Visit.objects.select_related("patient", "appointment").all()
    serializer_class = VisitSerializer
    permission_map = EDIT
