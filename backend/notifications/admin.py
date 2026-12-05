from django.contrib import admin

from .models import EmailLog


@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = ("company", "to", "subject", "event", "status", "created_at")
    list_filter = ("status", "event")
    search_fields = ("to", "subject")
    readonly_fields = (
        "company",
        "to",
        "subject",
        "event",
        "related_type",
        "related_id",
        "status",
        "error",
        "created_at",
    )
