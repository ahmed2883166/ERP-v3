from django.contrib import admin

from .models import Cheque


@admin.register(Cheque)
class ChequeAdmin(admin.ModelAdmin):
    list_display = (
        "cheque_number",
        "kind",
        "bank_name",
        "amount",
        "due_date",
        "status",
        "customer",
        "supplier",
    )
    list_filter = ("kind", "status", "bank_name")
    search_fields = ("cheque_number", "bank_name")
