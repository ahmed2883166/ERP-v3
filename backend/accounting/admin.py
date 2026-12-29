from django.contrib import admin

from .models import AccountPeriodBalance, ChartOfAccount, JournalEntry, JournalLine


class NoDeleteAdmin(admin.ModelAdmin):
    """قيد اليومية لا يُحذف — لا من الشاشة ولا من قاعدة البيانات.

    قاعدة أحمد (٢٧ ديسمبر ٢٠٢٦): التصحيح بقيد عكسي، والمسودة تُلغى بحالة
    «ملغى» وتبقى في السجل. الإدارة كانت مسارًا مفتوحًا لحذف قيد **مرحّل**
    نهائيًا بلا أثر (سطوره تُحذف معه بـCASCADE)، فتُقفل هنا لكل الحالات.
    """

    def has_delete_permission(self, request, obj=None):  # noqa: ARG002
        return False


@admin.register(JournalEntry)
class JournalEntryAdmin(NoDeleteAdmin):
    list_display = ("number", "company", "entry_date", "status", "description", "source_type")
    list_filter = ("status", "source_type", "company")
    search_fields = ("number", "description", "source_id")


@admin.register(JournalLine)
class JournalLineAdmin(NoDeleteAdmin):
    list_display = ("entry", "account", "debit", "credit")
    search_fields = ("entry__number", "account__code", "account__name_ar")


admin.site.register(ChartOfAccount)


@admin.register(AccountPeriodBalance)
class AccountPeriodBalanceAdmin(admin.ModelAdmin):
    list_display = ("company", "account", "year", "month", "opening", "debit", "credit", "closing", "computed_at")
    list_filter = ("year", "month", "company")
    search_fields = ("account__code", "account__name_ar")
    readonly_fields = ("computed_at",)
