"""لوحة الإدارة لملفات الاستحقاقات — للعرض فقط.

هذه النماذج مالية: كل صف يُنشئ قيودًا وحركات خزينة. التعديل أو الحذف من
لوحة الإدارة كان يكتب في الدفاتر بلا قيد ولا تدقيق ولا حارس فترة، فصار
الإدارة للقراءة فقط: الإنشاء والتحويل والتشغيل من الشاشات والخدمات.
"""

from django.contrib import admin

from .models import (
    Accrual,
    AccrualInstallment,
    AccrualPayment,
    AccrualPaymentAllocation,
    Amortization,
    Prepayment,
)


class ReadOnlyAdmin(admin.ModelAdmin):
    """عرض بلا كتابة: لا إضافة ولا تعديل ولا حذف من الإدارة."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Accrual)
class AccrualAdmin(ReadOnlyAdmin):
    list_display = ("id", "company", "description", "amount", "due_date", "status")
    list_filter = ("status", "company")


@admin.register(AccrualPayment)
class AccrualPaymentAdmin(ReadOnlyAdmin):
    list_display = ("id", "company", "accrual", "amount", "payment_date")
    list_filter = ("company",)


@admin.register(Prepayment)
class PrepaymentAdmin(ReadOnlyAdmin):
    list_display = ("id", "company", "description", "total_amount", "months", "start_month", "status")
    list_filter = ("status", "company")
    search_fields = ("description",)


@admin.register(Amortization)
class AmortizationAdmin(ReadOnlyAdmin):
    list_display = ("id", "company", "prepayment", "year", "month", "amount", "status")
    list_filter = ("status", "year", "company")


@admin.register(AccrualInstallment)
class AccrualInstallmentAdmin(ReadOnlyAdmin):
    list_display = ("id", "company", "accrual", "due_date", "amount")
    list_filter = ("company",)


@admin.register(AccrualPaymentAllocation)
class AccrualPaymentAllocationAdmin(ReadOnlyAdmin):
    list_display = ("id", "payment", "installment", "amount")
