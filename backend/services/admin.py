from django.contrib import admin

from .models import ServiceContract, ServiceOrder


@admin.register(ServiceContract)
class ServiceContractAdmin(admin.ModelAdmin):
    list_display = ["title", "company", "customer", "status", "total_amount"]
    list_filter = ["company", "status"]


@admin.register(ServiceOrder)
class ServiceOrderAdmin(admin.ModelAdmin):
    list_display = ["title", "company", "customer", "status", "amount"]
    list_filter = ["company", "status"]
