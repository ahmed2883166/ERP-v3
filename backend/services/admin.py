from django.contrib import admin

from .models import ServiceBillingCycle, ServiceContract, ServiceOrder, ServiceWorkOrderMaterial


@admin.register(ServiceContract)
class ServiceContractAdmin(admin.ModelAdmin):
    list_display = ["title", "company", "branch", "customer", "billing_mode", "status", "price"]
    list_filter = ["company", "billing_mode", "status"]


@admin.register(ServiceOrder)
class ServiceOrderAdmin(admin.ModelAdmin):
    list_display = ["title", "company", "branch", "customer", "technician", "status", "priority", "amount"]
    list_filter = ["company", "status", "priority"]


@admin.register(ServiceWorkOrderMaterial)
class ServiceWorkOrderMaterialAdmin(admin.ModelAdmin):
    list_display = ["order", "product", "warehouse", "quantity", "consumed", "total_cost"]
    list_filter = ["consumed"]


@admin.register(ServiceBillingCycle)
class ServiceBillingCycleAdmin(admin.ModelAdmin):
    list_display = ["contract", "period_start", "period_end", "amount", "status", "sales_invoice"]
    list_filter = ["company", "status"]
