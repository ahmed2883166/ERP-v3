from django.contrib import admin

from .models import Driver, Shipment, Trip, Vehicle


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ["plate_number", "company", "model", "status"]
    list_filter = ["company", "status"]


@admin.register(Driver)
class DriverAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "phone", "is_active"]
    list_filter = ["company", "is_active"]


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ["origin", "destination", "company", "status", "price"]
    list_filter = ["company", "status"]


@admin.register(Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ["origin", "destination", "vehicle", "company", "status"]
    list_filter = ["company", "status"]
