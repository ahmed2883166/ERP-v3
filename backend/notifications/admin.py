from django.contrib import admin

from .models import EmailLog


@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    """سجل البريد في لوحة الإدارة: مقصور على شركة المستخدم.

    التسجيل كان بلا أي تصفية، فموظف شركة يدخل اللوحة يقرأ بريد كل
    الشركات (نفس عيب السطح في الـAPI — L-011).
    """

    list_display = ("company", "to", "subject", "event", "status", "created_at")

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        user = request.user
        if user.is_superuser:
            return queryset
        company_id = getattr(user, "company_id", None)
        if company_id is None:
            return queryset.none()
        return queryset.filter(company_id=company_id)

    def has_module_permission(self, request):
        user = request.user
        return bool(user.is_superuser or getattr(user, "company_id", None))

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
