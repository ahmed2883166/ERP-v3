from django.contrib import admin

from .models import (
    BankReconciliation,
    CarriedOutstanding,
    StatementImportMapping,
    StatementLine,
    StatementMatchAllocation,
)


@admin.register(BankReconciliation)
class BankReconciliationAdmin(admin.ModelAdmin):
    list_display = (
        "treasury_account",
        "year",
        "month",
        "status",
        "statement_balance",
        "difference",
        "completed_at",
    )
    list_filter = ("status", "year", "month")
    search_fields = ("treasury_account__name",)


@admin.register(StatementLine)
class StatementLineAdmin(admin.ModelAdmin):
    list_display = ("reconciliation", "line_date", "amount", "matched_entry")
    list_filter = ("line_date",)


@admin.register(CarriedOutstanding)
class CarriedOutstandingAdmin(admin.ModelAdmin):
    list_display = ("reconciliation", "journal_entry", "amount", "kind")
    list_filter = ("kind",)


@admin.register(StatementMatchAllocation)
class StatementMatchAllocationAdmin(admin.ModelAdmin):
    list_display = ("statement_line", "journal_entry", "amount")


@admin.register(StatementImportMapping)
class StatementImportMappingAdmin(admin.ModelAdmin):
    list_display = ("company", "treasury_account", "name")
