from django.contrib import admin

from .models import TaxFilingRecord, TaxFilingSetting


@admin.register(TaxFilingSetting)
class TaxFilingSettingAdmin(admin.ModelAdmin):
    list_display = ("company", "frequency", "due_day", "enabled")


@admin.register(TaxFilingRecord)
class TaxFilingRecordAdmin(admin.ModelAdmin):
    list_display = ("company", "period_key", "due_date", "filed_at", "filed_by")
    list_filter = ("period_key",)
