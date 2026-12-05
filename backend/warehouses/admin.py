from django.contrib import admin

from .models import StorageLocation, Warehouse, WarehouseTransfer, WarehouseTransferLine


@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "branch", "is_transit", "is_default", "is_active")
    list_filter = ("branch", "is_transit", "is_default", "is_active")
    search_fields = ("code", "name")


@admin.register(StorageLocation)
class StorageLocationAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "warehouse", "parent", "kind", "is_active")
    list_filter = ("warehouse", "kind", "is_active")
    search_fields = ("code", "name")


class WarehouseTransferLineInline(admin.TabularInline):
    model = WarehouseTransferLine
    extra = 0


@admin.register(WarehouseTransfer)
class WarehouseTransferAdmin(admin.ModelAdmin):
    list_display = ("number", "from_warehouse", "to_warehouse", "transfer_date", "status")
    list_filter = ("status", "branch")
    inlines = [WarehouseTransferLineInline]
