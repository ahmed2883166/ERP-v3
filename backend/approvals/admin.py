from django.contrib import admin

from .models import DiscountApprovalPolicy, FinancialApprovalRequest


@admin.register(DiscountApprovalPolicy)
class DiscountApprovalPolicyAdmin(admin.ModelAdmin):
    list_display = ("company", "sales_max_discount_pct",
                    "sales_max_discount_amount", "is_active")


@admin.register(FinancialApprovalRequest)
class FinancialApprovalRequestAdmin(admin.ModelAdmin):
    list_display = ("company", "doc_type", "document_number", "status",
                    "requested_amount")
    list_filter = ("doc_type", "status")
