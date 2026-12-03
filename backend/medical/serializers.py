from rest_framework import serializers

from .models import Appointment, Patient, Visit


class PatientSerializer(serializers.ModelSerializer):
    class Meta:
        model = Patient
        fields = [
            "id", "company", "name", "phone", "age", "gender", "address",
            "date_of_birth", "national_id", "created_at",
        ]
        read_only_fields = ["company", "created_at"]


class AppointmentSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.name", read_only=True)

    class Meta:
        model = Appointment
        fields = [
            "id", "company", "patient", "patient_name", "appointment_date",
            "doctor_name", "status", "notes",
        ]
        read_only_fields = ["company"]


class VisitSerializer(serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.name", read_only=True)

    class Meta:
        model = Visit
        fields = [
            "id", "company", "patient", "patient_name", "appointment",
            "visit_date", "doctor_name", "diagnosis", "total_amount",
            "notes", "created_at",
        ]
        read_only_fields = ["company", "created_at"]
