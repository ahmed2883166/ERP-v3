from django.contrib import admin

from .models import CashCommitment, CashCommitmentPayment


@admin.register(CashCommitment)
class CashCommitmentAdmin(admin.ModelAdmin):
    list_display = ("title", "type", "amount", "currency", "due_date", "status")
    list_filter = ("type", "status", "company")
    search_fields = ("title", "description")


@admin.register(CashCommitmentPayment)
class CashCommitmentPaymentAdmin(admin.ModelAdmin):
    list_display = ("commitment", "payment_date", "amount", "amount_base",
                    "status")
    list_filter = ("status", "commitment__company")
