from django.contrib import admin

from .models import (
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierPayment,
)


class PurchaseOrderLineInline(admin.TabularInline):
    model = PurchaseOrderLine
    extra = 0


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "supplier", "order_date", "status", "total"]
    list_filter = ["company", "status"]
    inlines = [PurchaseOrderLineInline]


class PurchaseInvoiceLineInline(admin.TabularInline):
    model = PurchaseInvoiceLine
    extra = 0


@admin.register(PurchaseInvoice)
class PurchaseInvoiceAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "supplier", "invoice_date", "status", "total"]
    list_filter = ["company", "status"]
    inlines = [PurchaseInvoiceLineInline]


class PurchaseReturnLineInline(admin.TabularInline):
    model = PurchaseReturnLine
    extra = 0


@admin.register(PurchaseReturn)
class PurchaseReturnAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "supplier", "return_date", "status", "total"]
    list_filter = ["company", "status"]
    inlines = [PurchaseReturnLineInline]


@admin.register(SupplierPayment)
class SupplierPaymentAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "supplier", "payment_date", "amount"]
    list_filter = ["company"]
