from django.contrib import admin

from .models import (
    PettyCashCount,
    PettyCashCustodianHandover,
    PettyCashExpense,
    PettyCashFund,
    PettyCashSettlement,
)


@admin.register(PettyCashFund)
class PettyCashFundAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "company", "custodian", "approved_amount",
                    "status")
    list_filter = ("status", "company")
    search_fields = ("name", "code", "custodian__full_name_ar")


@admin.register(PettyCashExpense)
class PettyCashExpenseAdmin(admin.ModelAdmin):
    list_display = ("fund", "expense_date", "description", "amount", "status")
    list_filter = ("status", "fund__company")
    search_fields = ("description", "receipt_ref")


@admin.register(PettyCashSettlement)
class PettyCashSettlementAdmin(admin.ModelAdmin):
    list_display = ("fund", "settlement_date", "replenishment_amount", "status")
    list_filter = ("status", "fund__company")


@admin.register(PettyCashCount)
class PettyCashCountAdmin(admin.ModelAdmin):
    list_display = ("fund", "count_date", "counted_amount", "expected_amount",
                    "difference")
    list_filter = ("fund__company",)


@admin.register(PettyCashCustodianHandover)
class PettyCashCustodianHandoverAdmin(admin.ModelAdmin):
    list_display = ("fund", "handover_date", "from_employee", "to_employee",
                    "difference")
    list_filter = ("fund__company",)
