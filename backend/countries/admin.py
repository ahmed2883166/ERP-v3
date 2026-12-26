"""شاشة إدارة الحزم — للقراءة والمراجعة لا للتحرير اليومي.

الأرقام القانونية تُضاف بحزمة إصدار جديدة (هجرة أو أمر)، لا بتحرير صف
سارٍ من شاشة الإدارة: الشركة التي احتسبت على إصدار تظل قادرة على إعادة
إنتاج أرقامها.
"""

from django.contrib import admin

from .models import (
    Country,
    CountryPack,
    CurrencyFormat,
    PackChartAccount,
    PackEInvoiceProfile,
    PackInsuranceVersion,
    PackPayrollRule,
    PackReport,
    PackTaxCode,
    PackWhtRate,
)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):  # noqa: ARG002
        return False

    def has_change_permission(self, request, obj=None):  # noqa: ARG002
        return False

    def has_delete_permission(self, request, obj=None):  # noqa: ARG002
        return False


@admin.register(Country)
class CountryAdmin(admin.ModelAdmin):
    list_display = ("code", "name_ar", "is_active", "default_currency", "sort_order")
    list_filter = ("is_active",)
    search_fields = ("code", "name_ar", "name_en")


@admin.register(CountryPack)
class CountryPackAdmin(admin.ModelAdmin):
    list_display = ("country", "version", "effective_from", "effective_to", "status")
    list_filter = ("status", "country")
    search_fields = ("version", "source_note")


for _model in (
    PackInsuranceVersion,
    PackTaxCode,
    PackWhtRate,
    PackChartAccount,
    PackPayrollRule,
    PackReport,
    PackEInvoiceProfile,
    CurrencyFormat,
):
    admin.site.register(_model, ReadOnlyAdmin)
