from django.contrib import admin

from .models import ResetRequest


@admin.register(ResetRequest)
class ResetRequestAdmin(admin.ModelAdmin):
    list_display = ("company_name", "user", "created_at", "expires_at", "used_at")
    list_filter = ("used_at",)
    search_fields = ("company_name", "user__username")
    readonly_fields = (
        "user", "token_hash", "company_name", "company_id",
        "backup_filename", "backup_size", "backup_created_at",
        "created_at", "expires_at", "used_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
