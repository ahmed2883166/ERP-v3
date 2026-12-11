from django.contrib import admin

from .models import TaxCode, VatReturn, WithholdingTaxRate


@admin.register(TaxCode)
class TaxCodeAdmin(admin.ModelAdmin):
    list_display = ("company", "code", "name", "rate", "category", "is_recoverable", "is_active")
    list_filter = ("category", "is_active", "is_recoverable")


@admin.register(WithholdingTaxRate)
class WithholdingTaxRateAdmin(admin.ModelAdmin):
    list_display = ("company", "name", "rate", "is_active")


@admin.register(VatReturn)
class VatReturnAdmin(admin.ModelAdmin):
    list_display = ("company", "period_key", "status", "net_payable")
    list_filter = ("status",)

    def has_delete_permission(self, request, obj=None):
        """الحذف للمسودة وحدها، كما في VatReturnViewSet.perform_destroy.

        الإقرار المقدَّم له سجل تقديم في التقويم الضريبي (يُبقي الفترة
        مقدَّمة) وقيد تسوية إن سُوّي، وحذفه من الإدارة يتركهما معلَّقين
        بلا مستند يفسّرهما.

        obj=None هو طلب حذف جماعي من قائمة الإدارة («حذف المحدد»): يُمنع
        كله لأن القائمة قد تضم إقرارًا مقدَّمًا؛ الحذف فردي للمسودة فقط.
        """
        if obj is None:
            return False
        return obj.status == VatReturn.Status.DRAFT
