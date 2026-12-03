from django.contrib import admin

from .models import Category, Product, SalesInvoice, SalesInvoiceLine, Stock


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
