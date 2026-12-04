from django.contrib import admin

from .models import Attachment


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    list_display = ("original_name", "company", "content_type", "object_id", "size")
    list_filter = ("content_type",)
