from django.contrib import admin

from .models import Vehicle, VehicleExpense, VehicleReservation


@admin.register(Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ["chassis_number", "make", "model_name", "year", "company", "branch", "status"]
    list_filter = ["company", "branch", "status"]
    search_fields = ["chassis_number", "engine_number", "make", "model_name"]


@admin.register(VehicleExpense)
class VehicleExpenseAdmin(admin.ModelAdmin):
    list_display = ["number", "vehicle", "kind", "amount", "expense_date", "status"]
    list_filter = ["company", "kind", "status"]


@admin.register(VehicleReservation)
class VehicleReservationAdmin(admin.ModelAdmin):
    list_display = ["number", "vehicle", "customer", "deposit_amount", "reserved_until", "status"]
    list_filter = ["company", "status"]
