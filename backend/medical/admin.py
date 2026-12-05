from django.contrib import admin

from .models import (
    Appointment,
    InsuranceClaim,
    LabOrder,
    Patient,
    Prescription,
    PrescriptionLine,
    Visit,
    VisitInvoice,
    VisitPayment,
)


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "phone", "insurance_company", "gender"]
    list_filter = ["company", "gender"]
    search_fields = ["name", "phone", "national_id"]


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ["patient", "appointment_date", "doctor", "status"]
    list_filter = ["company", "status"]


@admin.register(Visit)
class VisitAdmin(admin.ModelAdmin):
    list_display = ["number", "patient", "visit_date", "doctor", "status"]
    list_filter = ["company", "status"]


@admin.register(Prescription)
class PrescriptionAdmin(admin.ModelAdmin):
    list_display = ["visit", "status"]
    list_filter = ["company", "status"]


@admin.register(PrescriptionLine)
class PrescriptionLineAdmin(admin.ModelAdmin):
    list_display = ["medicine_name", "quantity", "dispensed", "external"]


@admin.register(LabOrder)
class LabOrderAdmin(admin.ModelAdmin):
    list_display = ["visit", "kind", "test_name", "price", "status"]
    list_filter = ["company", "kind", "status"]


@admin.register(VisitInvoice)
class VisitInvoiceAdmin(admin.ModelAdmin):
    list_display = ["number", "visit", "total_amount", "status"]
    list_filter = ["company", "status"]


@admin.register(VisitPayment)
class VisitPaymentAdmin(admin.ModelAdmin):
    list_display = ["invoice", "kind", "amount", "status"]
    list_filter = ["company", "kind", "status"]


@admin.register(InsuranceClaim)
class InsuranceClaimAdmin(admin.ModelAdmin):
    list_display = ["number", "invoice", "claimed_amount", "status"]
    list_filter = ["company", "status"]
