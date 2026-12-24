from django.contrib import admin
from django.core.exceptions import PermissionDenied

from .models import ActivityType, CompanyModule, Module


@admin.register(Module)
class ModuleAdmin(admin.ModelAdmin):
    """سجل الموديولات: `code` و`is_core` للقراءة فقط من لوحة الإدارة.

    `is_core=True` يعني «موديول نواة»: يعدّي حارس تعطيل الموديولات دائمًا،
    ويُفعَّل لكل الشركات القائمة في أول `migrate` — أي أن تعديله من هنا يفتح
    وحدة كاملة لكل الشركات فورًا، ويبقى شغالًا حتى أول ترحيل. مصدر القيمة
    الصحيح هو سجل الكود (`modules/registry.py`) الذي يكتبه `sync_registry()`
    على كل `post_migrate`، فلا يُترك التعديل لخطأ نقر في لوحة الإدارة.
    """

    readonly_fields = ("code", "is_core")
    list_display = ("code", "name_ar", "is_core", "is_available")
    list_filter = ("is_core", "is_available")
    search_fields = ("code", "name_ar", "name_en")


admin.site.register(ActivityType)


@admin.register(CompanyModule)
class CompanyModuleAdmin(admin.ModelAdmin):
    """تفعيل موديول من اللوحة يمرّ بفحص ترخيص نشاطه.

    `activate_module` يفحص النشاط، واللوحة كانت تكتب `is_active` على الصف
    مباشرة فتفتح نشاطًا خارج الترخيص بلا أي فحص. الإيقاف لا يُمنع: تقليل
    الاستخدام لا يخرج عن الترخيص.
    """

    list_display = ("company", "module", "is_active")
    list_filter = ("is_active",)

    def save_model(self, request, obj, form, change):
        activating = obj.is_active and (not change or "is_active" in getattr(form, "changed_data", ()))
        if activating:
            from core import entitlements

            module = obj.module
            code = module.activity.code if module.activity_id else ""
            label = (module.name_ar or code) if code else ""
            try:
                entitlements.assert_activity_allowed(code, label=label)
            except entitlements.EntitlementError as exc:
                raise PermissionDenied(str(exc)) from None
        super().save_model(request, obj, form, change)
