from django.contrib import admin

from .models import TaxCode, VatReturn, WithholdingTaxRate


@admin.register(TaxCode)
class TaxCodeAdmin(admin.ModelAdmin):
    list_display = ("company", "code", "name", "rate", "category",
                    "is_recoverable", "is_active")
    list_filter = ("category", "is_active", "is_recoverable")


@admin.register(WithholdingTaxRate)
class WithholdingTaxRateAdmin(admin.ModelAdmin):
    list_display = ("company", "name", "rate", "is_active")


@admin.register(VatReturn)
class VatReturnAdmin(admin.ModelAdmin):
    list_display = ("company", "period_key", "status", "net_payable")
    list_filter = ("status",)
