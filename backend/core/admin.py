from django.contrib import admin
from django.core import checks

from .models import Branch, Company, CspReport, Currency, FiscalYear, Period, User


class CompanyScopedAdmin(admin.ModelAdmin):
    """لوحة الإدارة مقصورة على شركة المستخدم (L-014).

    `core/services.py` يمنح مدير الشركة `is_staff=True`، واللوحة كانت
    بلا أي تصفية: أي موظف يدخلها يقرأ صفوف كل الشركات، ومنحه صلاحية
    نموذج واحد يفتحه على الشركات كلها. المشرف العام وحده يرى الكل.
    """

    company_field = "company"

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        user = request.user
        if user.is_superuser:
            return queryset
        company_id = getattr(user, "company_id", None)
        if company_id is None:
            return queryset.none()
        return queryset.filter(**{self.company_field: company_id})


class CompanyAdmin(CompanyScopedAdmin):
    company_field = "pk"

    def has_add_permission(self, request):
        return bool(request.user.is_superuser)

    def has_delete_permission(self, request, obj=None):
        return bool(request.user.is_superuser)


class BranchAdmin(CompanyScopedAdmin):
    list_display = ("name", "company", "is_main")


class UserAdmin(CompanyScopedAdmin):
    """حقول الترقية مقفولة (L-014).

    الفورم كان يضم `is_superuser` و`is_staff` و`company` و`groups` و
    `user_permissions`: أي staff يقدر يعدّل مستخدمًا يعلّم `is_superuser`
    على نفسه. الحقول دي تبقى للعرض فقط.
    """

    list_display = ("username", "company", "branch", "role", "is_active")

    def has_add_permission(self, request):
        """الإضافة من لوحة الإدارة للسوبر يوزر فقط.

        قفل company وpassword للعرض خلّى الإضافة من اللوحة تطلع مستخدمًا
        بلا شركة وبلا كلمة مرور (يتخفّى بعد فلترة الشركة ولا يقدر يدخل).
        إضافة المستخدمين مسارها الشاشة المخصصة (/core/users/) التي تملأ
        الشركة وتضع كلمة مرور مؤقتة.
        """
        return bool(request.user.is_superuser)

    readonly_fields = (
        "is_superuser",
        "is_staff",
        "company",
        "groups",
        "user_permissions",
        "last_login",
        "date_joined",
        "password",
    )


class FiscalYearAdmin(CompanyScopedAdmin):
    pass


class PeriodAdmin(CompanyScopedAdmin):
    pass


admin.site.register(Currency)
admin.site.register(Company, CompanyAdmin)
admin.site.register(Branch, BranchAdmin)
admin.site.register(User, UserAdmin)
admin.site.register(FiscalYear, FiscalYearAdmin)
admin.site.register(Period, PeriodAdmin)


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


@checks.register()
def admin_company_scope_check(app_configs, **kwargs):
    """حارس CI: أي ModelAdmin لموديل فيه حقل company لازم يورّث CompanyScopedAdmin.

    اللوحة بلا تصفية كانت تفتح صفوف كل الشركات (L-014). الحارس يمنع
    تسجيلًا جديدًا غير مُقيَّد. يُسجَّل تحذيرًا لا خطأً لأن تسجيلات قديمة
    في وحدات خارج نطاق هذا الباتش لسه بلا تصفية — تحويله لخطأ يحتاج
    ترحيلها كلها، والاختبار tests_dec18_admin_boundaries يمنع زيادة العدد.
    """
    from django.contrib import admin as django_admin

    problems = []
    for model, model_admin in django_admin.site._registry.items():
        field_names = {field.name for field in model._meta.get_fields()}
        if "company" not in field_names:
            continue
        if isinstance(model_admin, CompanyScopedAdmin):
            continue
        problems.append(
            checks.Warning(
                f"{model._meta.label} مسجَّل في لوحة الإدارة بلا تضييق شركة.",
                hint="اجعل الـModelAdmin يورّث core.admin.CompanyScopedAdmin.",
                obj=model_admin.__class__,
                id="core.W001",
            )
        )
    return problems
