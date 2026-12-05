from django.contrib import admin

from .models import AccountPeriodBalance, ChartOfAccount, JournalEntry, JournalLine

admin.site.register(ChartOfAccount)
admin.site.register(JournalEntry)
admin.site.register(JournalLine)


@admin.register(AccountPeriodBalance)
class AccountPeriodBalanceAdmin(admin.ModelAdmin):
    list_display = ("company", "account", "year", "month", "opening", "debit", "credit", "closing", "computed_at")
    list_filter = ("year", "month", "company")
    search_fields = ("account__code", "account__name_ar")
    readonly_fields = ("computed_at",)
