from django.contrib import admin

from .models import ExchangeRate, FxInvoiceRevaluation


@admin.register(ExchangeRate)
class ExchangeRateAdmin(admin.ModelAdmin):
    list_display = ("company", "currency", "rate_date", "rate")
    list_filter = ("currency", "rate_date")
    search_fields = ("currency__code",)


@admin.register(FxInvoiceRevaluation)
class FxInvoiceRevaluationAdmin(admin.ModelAdmin):
    list_display = ("company", "currency", "invoice_kind", "as_of_date", "difference", "status")
    list_filter = ("status", "invoice_kind", "currency")
