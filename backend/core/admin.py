from django.contrib import admin

from .models import Branch, Company, CspReport, Currency, FiscalYear, Period, User

admin.site.register(Currency)
admin.site.register(Company)
admin.site.register(Branch)
admin.site.register(User)
admin.site.register(FiscalYear)
admin.site.register(Period)


@admin.register(CspReport)
class CspReportAdmin(admin.ModelAdmin):
    """مراجعة تقارير CSP: للقراءة فقط، بلا إضافة أو تعديل من اللوحة."""

    list_display = ("created_at", "effective_directive", "violated_directive", "blocked_uri", "document_uri")
    list_filter = ("disposition", "effective_directive")
    search_fields = ("blocked_uri", "document_uri", "violated_directive")
    date_hierarchy = "created_at"
    readonly_fields = (
        "created_at",
        "document_uri",
        "blocked_uri",
        "violated_directive",
        "effective_directive",
        "disposition",
        "source_file",
        "line_number",
        "user_agent",
        "raw",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
