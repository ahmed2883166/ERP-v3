from django.contrib import admin

from .models import CostCenter


@admin.register(CostCenter)
class CostCenterAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "is_active", "created_at")
    list_filter = ("company", "is_active")
    search_fields = ("code", "name")
