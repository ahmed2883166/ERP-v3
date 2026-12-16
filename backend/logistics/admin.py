from django.contrib import admin

from .models import (
    Driver,
    DriverCustody,
    InsuranceRelease,
    OwnerAdvance,
    OwnerAgreement,
    OwnerClaim,
    OwnerProfile,
    OwnerSettlement,
    RoutePrice,
    ShipperProfile,
    Shipment,
    Trip,
    Vehicle,
    Waybill,
    WaybillExtraCharge,
)


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ["plate_number", "company", "owner", "model", "status"]
    list_filter = ["company", "status"]


@admin.register(Driver)
class DriverAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "owner", "phone", "is_active"]
    list_filter = ["company", "is_active"]


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ["origin", "destination", "company", "status", "price"]
    list_filter = ["company", "status"]


@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ["origin", "destination", "vehicle", "company", "status"]
    list_filter = ["company", "status"]


@admin.register(ShipperProfile)
class ShipperProfileAdmin(admin.ModelAdmin):
    list_display = ["customer", "company", "delegate", "is_active"]


@admin.register(OwnerProfile)
class OwnerProfileAdmin(admin.ModelAdmin):
    list_display = ["owner", "company", "country"]
    list_filter = ["company", "country"]


@admin.register(OwnerAgreement)
class OwnerAgreementAdmin(admin.ModelAdmin):
    list_display = ["owner", "company", "withholding_type", "withholding_rate", "is_active"]


@admin.register(RoutePrice)
class RoutePriceAdmin(admin.ModelAdmin):
    list_display = ["shipper", "origin", "destination", "price", "effective_from", "is_active"]
    list_filter = ["company", "shipper", "is_active"]


@admin.register(Waybill)
class WaybillAdmin(admin.ModelAdmin):
    list_display = ["number", "shipper", "owner", "origin", "destination", "client_price", "owner_price", "status"]
    list_filter = ["company", "shipper", "owner", "status"]
    search_fields = ["number", "shipper__name", "owner__name"]


@admin.register(WaybillExtraCharge)
class WaybillExtraChargeAdmin(admin.ModelAdmin):
    list_display = ["waybill", "kind", "amount", "bearer", "charge_date"]


@admin.register(OwnerClaim)
class OwnerClaimAdmin(admin.ModelAdmin):
    list_display = ["owner", "waybill", "kind", "amount", "amount_applied", "status"]
    list_filter = ["company", "status", "kind"]


@admin.register(DriverCustody)
class DriverCustodyAdmin(admin.ModelAdmin):
    list_display = ["driver", "owner", "waybill", "amount", "amount_recovered", "status"]


@admin.register(OwnerAdvance)
class OwnerAdvanceAdmin(admin.ModelAdmin):
    list_display = ["owner", "amount", "amount_recovered", "status"]


@admin.register(OwnerSettlement)
class OwnerSettlementAdmin(admin.ModelAdmin):
    list_display = ["number", "owner", "settlement_date", "gross_entitlement", "net_paid", "status"]


@admin.register(InsuranceRelease)
class InsuranceReleaseAdmin(admin.ModelAdmin):
    list_display = ["owner", "amount", "release_date", "status"]
