from django.contrib import admin

from .models import (
    Category,
    CustomerReceipt,
    InventoryValuationAssessment,
    PosSession,
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesQuotation,
    SalesReturn,
    Stock,
    StockAdjustment,
    StockCostLayer,
    StockMovement,
    StockTransfer,
    StockTransferReceipt,
)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "parent"]
    list_filter = ["company"]


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ["name", "sku", "barcode", "company", "sale_price", "is_active"]
    list_filter = ["company", "is_active"]
    search_fields = ["name", "sku", "barcode"]


@admin.register(Stock)
class StockAdmin(admin.ModelAdmin):
    list_display = ["product", "branch", "quantity"]
    list_filter = ["company", "branch"]


class SalesInvoiceLineInline(admin.TabularInline):
    model = SalesInvoiceLine
    extra = 0


@admin.register(SalesInvoice)
class SalesInvoiceAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "invoice_date", "payment_method", "status", "total"]
    list_filter = ["company", "status", "payment_method"]
    inlines = [SalesInvoiceLineInline]


@admin.register(StockCostLayer)
class StockCostLayerAdmin(admin.ModelAdmin):
    list_display = ["product", "branch", "quantity", "unit_cost", "created_at"]
    list_filter = ["company", "branch"]


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ["product", "branch", "kind", "quantity", "unit_cost", "created_at"]
    list_filter = ["company", "kind"]


@admin.register(SalesQuotation)
class SalesQuotationAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "quotation_date", "status", "total"]
    list_filter = ["company", "status"]


@admin.register(SalesOrder)
class SalesOrderAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "order_date", "status", "total"]
    list_filter = ["company", "status"]


@admin.register(SalesReturn)
class SalesReturnAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "return_date", "status", "total"]
    list_filter = ["company", "status"]


@admin.register(CustomerReceipt)
class CustomerReceiptAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "customer", "receipt_date", "amount"]
    list_filter = ["company"]


@admin.register(StockTransfer)
class StockTransferAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "from_branch", "to_branch", "status"]
    list_filter = ["company", "status"]


@admin.register(StockAdjustment)
class StockAdjustmentAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "branch", "kind", "status"]
    list_filter = ["company", "status"]

    def get_readonly_fields(self, request, obj=None):
        """مستند مرحّل: الفرع والنوع والتاريخ مقفولة في الإدارة كذلك.

        تعديلها من هنا كان يترك الحركة والقيد في الفرع القديم والمستند
        يقول الجديد — نفس الحارس المطلوب في الـAPI.
        """
        from retail.models import StockAdjustment

        if obj is not None and obj.status != StockAdjustment.Status.DRAFT:
            return ("company", "branch", "kind", "status", "adjustment_date", "number", "journal_entry")
        return ()


@admin.register(PosSession)
class PosSessionAdmin(admin.ModelAdmin):
    list_display = ["id", "company", "branch", "status", "opened_at", "closed_at"]
    list_filter = ["company", "status"]


@admin.register(InventoryValuationAssessment)
class InventoryValuationAssessmentAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "branch", "product", "nrv_per_unit", "adjustment_amount", "status"]
    list_filter = ["company", "status"]


@admin.register(StockTransferReceipt)
class StockTransferReceiptAdmin(admin.ModelAdmin):
    list_display = ["number", "company", "transfer", "receipt_date", "close_transfer"]
    list_filter = ["company"]
