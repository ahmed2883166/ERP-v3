from django.contrib import admin

from .models import (
    CustomerRefund,
    LandedCostAllocation,
    LandedCostDocument,
    LandedCostLine,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    PurchaseServiceAcceptance,
    PurchaseServiceAcceptanceLine,
    SupplierRefund,
)


@admin.register(PurchaseRequisition)
class PurchaseRequisitionAdmin(admin.ModelAdmin):
    list_display = ("number", "company", "department", "status", "total")
    list_filter = ("status",)


@admin.register(PurchaseRequisitionLine)
class PurchaseRequisitionLineAdmin(admin.ModelAdmin):
    list_display = ("requisition", "product", "quantity", "line_total")


@admin.register(LandedCostDocument)
class LandedCostDocumentAdmin(admin.ModelAdmin):
    list_display = ("number", "company", "purchase_invoice", "status", "total_amount")
    list_filter = ("status",)


@admin.register(LandedCostLine)
class LandedCostLineAdmin(admin.ModelAdmin):
    list_display = ("document", "kind", "amount")


@admin.register(LandedCostAllocation)
class LandedCostAllocationAdmin(admin.ModelAdmin):
    list_display = ("document", "product", "allocated_amount", "cost_method")


@admin.register(CustomerRefund)
class CustomerRefundAdmin(admin.ModelAdmin):
    list_display = ("number", "company", "customer", "status", "amount")
    list_filter = ("status",)


@admin.register(SupplierRefund)
class SupplierRefundAdmin(admin.ModelAdmin):
    list_display = ("number", "company", "supplier", "status", "amount")
    list_filter = ("status",)


@admin.register(PurchaseServiceAcceptance)
class PurchaseServiceAcceptanceAdmin(admin.ModelAdmin):
    list_display = ("number", "company", "purchase_order", "status")
    list_filter = ("status",)


@admin.register(PurchaseServiceAcceptanceLine)
class PurchaseServiceAcceptanceLineAdmin(admin.ModelAdmin):
    list_display = ("acceptance", "purchase_order_line", "quantity_accepted")
