from django.contrib import admin

from .models import EInvoiceRecord, EInvoiceSubmission, IntegrationSettings, RawPunch, ZakatReturn


@admin.register(IntegrationSettings)
class IntegrationSettingsAdmin(admin.ModelAdmin):
    list_display = ("company", "authority", "enabled", "environment")
    # الأسرار لا تظهر في لوحة الإدارة أبدًا.
    exclude = ("client_secret", "certificate", "private_key")


@admin.register(EInvoiceRecord)
class EInvoiceRecordAdmin(admin.ModelAdmin):
    list_display = ("sales_invoice", "authority", "status", "authority_reference")


@admin.register(EInvoiceSubmission)
class EInvoiceSubmissionAdmin(admin.ModelAdmin):
    list_display = ("record", "status", "attempts", "created_at")


@admin.register(ZakatReturn)
class ZakatReturnAdmin(admin.ModelAdmin):
    list_display = ("company", "period_start", "period_end", "base", "amount", "status")


@admin.register(RawPunch)
class RawPunchAdmin(admin.ModelAdmin):
    list_display = ("company", "device_code", "employee", "punched_at", "punch_type", "source")
