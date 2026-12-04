from django.contrib import admin

from .models import BudgetLine


@admin.register(BudgetLine)
class BudgetLineAdmin(admin.ModelAdmin):
    list_display = ("company", "fiscal_year", "account", "month", "amount")
    list_filter = ("fiscal_year", "month")
