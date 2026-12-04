from django.contrib import admin

from .models import PrintTemplateSetting


@admin.register(PrintTemplateSetting)
class PrintTemplateSettingAdmin(admin.ModelAdmin):
    list_display = ("company", "doc_type", "template")
    list_filter = ("doc_type", "template")
