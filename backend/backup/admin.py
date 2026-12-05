from django.contrib import admin

from .models import BackupRun, BackupSchedule, ResetRequest


@admin.register(BackupSchedule)
class BackupScheduleAdmin(admin.ModelAdmin):
    list_display = ("company", "frequency", "weekday", "time_of_day", "keep_n", "is_active", "last_run_at")
    list_filter = ("frequency", "is_active")
    search_fields = ("company__name",)


@admin.register(BackupRun)
class BackupRunAdmin(admin.ModelAdmin):
    list_display = ("company", "filename", "status", "size_bytes", "started_at", "finished_at")
    list_filter = ("status",)
    search_fields = ("filename", "company__name")
    readonly_fields = ("company", "schedule", "filename", "size_bytes", "status", "error", "started_at", "finished_at")

    def has_add_permission(self, request):
        return False


@admin.register(ResetRequest)
class ResetRequestAdmin(admin.ModelAdmin):
    list_display = ("company_name", "user", "created_at", "expires_at", "used_at")
    list_filter = ("used_at",)
    search_fields = ("company_name", "user__username")
    readonly_fields = (
        "user",
        "token_hash",
        "company_name",
        "company_id",
        "backup_filename",
        "backup_size",
        "backup_created_at",
        "created_at",
        "expires_at",
        "used_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
