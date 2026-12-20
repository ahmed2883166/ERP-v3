from django.contrib import admin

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
admin.site.register(CompanyModule)
