from django.contrib import admin

from .models import Appointment, Patient, Visit


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "phone", "age", "gender"]
    list_filter = ["company", "gender"]
    search_fields = ["name", "phone"]


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ["patient", "appointment_date", "doctor_name", "status"]
    list_filter = ["company", "status"]


@admin.register(Visit)
class VisitAdmin(admin.ModelAdmin):
    list_display = ["patient", "visit_date", "doctor_name", "total_amount"]
    list_filter = ["company"]
