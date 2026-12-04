from django.contrib import admin

from .models import VatReturn, WithholdingTaxRate


@admin.register(WithholdingTaxRate)
class WithholdingTaxRateAdmin(admin.ModelAdmin):
    list_display = ("company", "name", "rate", "is_active")


@admin.register(VatReturn)
class VatReturnAdmin(admin.ModelAdmin):
    list_display = ("company", "period_key", "status", "net_payable")
    list_filter = ("status",)
