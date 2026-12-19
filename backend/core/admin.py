from django.contrib import admin

from .models import Branch, Company, CspReport, Currency, FiscalYear, Period, User


def _admin_site_superuser_only(request) -> bool:
    """لوحة Django admin للمشرف العام وحده.

    مدير الشركة يُنشأ بـ``is_staff=True`` (وصلاحية ``core:manage`` تعني أن
    كل مدير شركة staff)، فكان يفتح لوحة Django الإدارية: لا ترشيح شركة في
    أي ModelAdmin، فمنح صلاحية نموذج واحد يفتح صفوف كل الشركات — وصفحات
    الإدارة لا تمر بصلاحيات المشروع ولا بترويسة الفرع. شاشات البرنامج
    كلها بديل كامل له، فلا حاجة عملية لمدير شركة داخل اللوحة.

    الحارس على اللوحة نفسها لا على نماذج مسجّلة اليوم: أي تسجيل جديد
    يرثه بلا تعديل.
    """
    user = getattr(request, "user", None)
    return bool(user is not None and user.is_active and user.is_superuser)


admin.site.has_permission = _admin_site_superuser_only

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
