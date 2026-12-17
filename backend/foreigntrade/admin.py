from django.contrib import admin

from .models import (
    CustomsDeclaration,
    LetterOfCredit,
    Shipment,
    ShipmentCost,
    ShipmentLine,
    ShipmentSale,
    ShipmentSaleLine,
)


class ShipmentLineInline(admin.TabularInline):
    model = ShipmentLine
    extra = 0


class ShipmentCostInline(admin.TabularInline):
    model = ShipmentCost
    extra = 0


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ("number", "supplier", "origin_country", "arrival_port", "status", "arrival_date")
    list_filter = ("status", "direction")
    search_fields = ("number", "reference", "bill_of_lading_no")
    inlines = [ShipmentLineInline, ShipmentCostInline]


@admin.register(LetterOfCredit)
class LetterOfCreditAdmin(admin.ModelAdmin):
    list_display = ("number", "bank_name", "supplier", "amount", "status", "expiry_date")
    list_filter = ("status",)
    search_fields = ("number", "bank_name")


@admin.register(CustomsDeclaration)
class CustomsDeclarationAdmin(admin.ModelAdmin):
    list_display = ("declaration_no", "shipment", "duty_amount", "vat_amount", "status")
    list_filter = ("status",)


admin.site.register(ShipmentSale)
admin.site.register(ShipmentSaleLine)
