from django.contrib import admin
from django.core import checks
from django.core.exceptions import PermissionDenied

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

    def get_readonly_fields(self, request, obj=None):
        """«الأنشطة» للقراءة فقط لغير المشرف العام في اللوحة.

        تفعيل نشاط يمرّ من مسار التفعيل الذي يفحص الترخيص ويفعّل الموديولات
        وقواعدها المحاسبية؛ كتابة القائمة مباشرة من `/admin/` كانت تفتح
        نشاطًا خارج الترخيص بلا أي فحص.
        """
        fields = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser and "activities" not in fields:
            fields.append("activities")
        return fields


class BranchAdmin(CompanyScopedAdmin):
    list_display = ("name", "company", "is_main")

    def has_add_permission(self, request):
        """إضافة فرع من اللوحة تمرّ بحدّ الترخيص كما يمرّ به الـAPI.

        اللوحة مسار سيرفر ثانٍ لإنشاء فرع: `assert_can_add_branch` كان في
        `BranchViewSet` وحده، فمن يملك `core.add_branch` كان ينشئ فرعًا فوق
        حد الترخيص من `/admin/`. الزر يُخفى عند بلوغ الحد أو حين لا يكون
        الترخيص سليمًا، والإضافة نفسها ممنوعة (Django يعيد فحص الإذن على
        POST فلا يكفي إخفاء الزر).
        """
        if not super().has_add_permission(request):
            return False
        if request.user.is_superuser:
            return True
        from core import entitlements

        company = getattr(request.user, "company", None)
        if company is None:
            return False
        try:
            entitlements.assert_can_add_branch(company, user=request.user)
        except Exception:  # noqa: BLE001 — حد مكتمل أو ترخيص غير سليم: لا إضافة
            return False
        return True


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

    def save_model(self, request, obj, form, change):
        """إعادة تفعيل حساب من اللوحة تستهلك مقعد ترخيص كما في الشاشة.

        الإضافة من اللوحة للمشرف العام وحده (أعلاه)، فيبقى المسار المفتوح
        لغير المشرف العام هو تعليم `is_active` على حساب موقوف — وهو نفس
        تجاوز حد المستخدمين الذي يُغلق في `UserViewSet.perform_update`.
        """
        if change and obj.is_active and "is_active" in getattr(form, "changed_data", ()):
            from core import entitlements

            try:
                entitlements.assert_can_activate_user(obj.company, user=request.user)
            except entitlements.EntitlementError as exc:
                raise PermissionDenied(str(exc)) from None
        super().save_model(request, obj, form, change)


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
    """حارس CI: لوحة الإدارة مقيّدة بشركة المستخدم لكل الموديلات (L-014).

    اللوحة بلا تصفية كانت تفتح صفوف كل الشركات، ومنح صلاحية نموذج واحد
    يفتحه على الشركات كلها. التضييق صار مركزيًا في
    ``install_company_scoped_admin`` فلا يحتاج كل تسجيل أن يورّث
    CompanyScopedAdmin؛ الحارس يتأكد أن التضييق المركزي مركّب، فلو أزاله
    أحد أو عطّل الاستدعاء ظهر خطأ في ``manage.py check`` وCI.
    """
    if getattr(admin.ModelAdmin.get_queryset, _SCOPE_FLAG, False):
        return []
    return [
        checks.Error(
            "تضييق لوحة الإدارة على شركة المستخدم غير مركّب — اللوحة تفتح صفوف كل الشركات.",
            hint="تأكد أن core.admin يُستورد (install_company_scoped_admin في آخر الملف).",
            id="core.E001",
        )
    ]


_SCOPE_FLAG = "_company_scope_installed"


def _model_has_company(model):
    """هل على الموديل حقل company مباشر؟"""
    return any(field.name == "company" for field in model._meta.get_fields())


def _scope_to_user_company(queryset, request, field="company"):
    """استعلام لوحة الإدارة مقتصرًا على شركة المستخدم.

    المشرف العام يرى الكل، ومن بلا شركة لا يرى شيئًا (لا شركة = لا نطاق).
    """
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return queryset.none()
    if getattr(user, "is_superuser", False):
        return queryset
    company_id = getattr(user, "company_id", None)
    if company_id is None:
        return queryset.none()
    return queryset.filter(**{field: company_id})


def install_company_scoped_admin():
    """تضييق كل لوحة الإدارة على شركة المستخدم — لا الستة في core وحدها.

    الإصلاح الأول (١٨ ديسمبر) قيّد Company/Branch/User/FiscalYear/Period
    فقط، وبقي ١٣٤ تسجيلًا لموديلات فيها حقل company مفتوحًا: موظف إداري
    في شركة، يمنحه المدير صلاحية نموذج واحد (مخزون أو عملاء)، يقرأ صفوف
    الشركات كلها من اللوحة — وهو نصّ العيب: «منح صلاحية نموذج يفتح كل
    الشركات».

    الحل هنا مركزي لا لكل تطبيق: `ModelAdmin.get_queryset` تُغلّف مرة
    واحدة فتسري على كل تسجيل قائم والمسجّل بعدها (الترتيب بين تطبيقات
    admin لا يهم لأن التعديل على الصنف نفسه)، وكذلك قوائم الاختيار في
    النماذج (`formfield_for_foreignkey`) حتى لا يُختار كائن شركة أخرى في
    حقل مرجعي. و`CompanyScopedAdmin` تبقى تعمل كما هي (لا تصفية مزدوجة).

    ملاحظة: التصفية على `company` المباشر وحده؛ موديل يصل لشركته عبر
    أبيه لا يشمله التضييق هنا، ولهذا يبقى حارس `core.E001` يتأكد أن
    التضييق مركّب.
    """
    if getattr(admin.ModelAdmin.get_queryset, _SCOPE_FLAG, False):
        return

    original_get_queryset = admin.ModelAdmin.get_queryset
    original_formfield_for_foreignkey = admin.ModelAdmin.formfield_for_foreignkey

    def get_queryset(self, request):
        queryset = original_get_queryset(self, request)
        if isinstance(self, CompanyScopedAdmin):
            return queryset
        model = getattr(self, "model", None)
        if model is None or not _model_has_company(model):
            return queryset
        return _scope_to_user_company(queryset, request, getattr(self, "company_field", "company"))

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if kwargs.get("queryset") is None:
            related_model = db_field.remote_field.model
            if _model_has_company(related_model):
                kwargs["queryset"] = _scope_to_user_company(related_model._default_manager.all(), request)
        return original_formfield_for_foreignkey(self, db_field, request, **kwargs)

    get_queryset._company_scope_installed = True  # type: ignore[attr-defined]
    admin.ModelAdmin.get_queryset = get_queryset
    admin.ModelAdmin.formfield_for_foreignkey = formfield_for_foreignkey


install_company_scoped_admin()
