from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "branch", "action", "resource_type", "label")
    list_filter = ("action", "resource_type", "branch", "created_at")
    search_fields = ("label", "resource_type")
    readonly_fields = (
        "company",
        "user",
        "branch",
        "action",
        "resource_type",
        "object_id",
        "label",
        "details",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
