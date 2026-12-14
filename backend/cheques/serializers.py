"""مسلسلات الشيكات."""

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import Cheque


class ChequeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    partner_name = serializers.CharField(read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True, default=None)
    journal_entry_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    reversal_entry_number = serializers.CharField(source="reversal_entry.number", read_only=True, default=None)
    is_overdue = serializers.BooleanField(read_only=True)
    # فرع الشيك هو أساس عزله (views.py)، لكنه لم يكن في الحقول فالواجهة
    # والتقارير لا تراه ولا تفلتر عليه. للقراءة فقط: الفرع يُملأ من الطلب.
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)

    class Meta:
        model = Cheque
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "kind",
            "kind_display",
            "cheque_number",
            "bank_name",
            "amount",
            "issue_date",
            "due_date",
            "customer",
            "supplier",
            "partner_name",
            "related_invoice_id",
            "related_invoice_number",
            "status",
            "status_display",
            "is_overdue",
            "treasury_account",
            "treasury_account_name",
            "journal_entry",
            "journal_entry_number",
            "reversal_entry",
            "reversal_entry_number",
            "clearance_receipt_id",
            "clearance_payment_id",
            "notes",
            "cleared_at",
            "deposit_date",
            "bounced_at",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "partner_name",
            "status",
            "status_display",
            "kind_display",
            "treasury_account_name",
            "journal_entry",
            "journal_entry_number",
            "reversal_entry",
            "reversal_entry_number",
            "clearance_receipt_id",
            "clearance_payment_id",
            "cleared_at",
            "deposit_date",
            "bounced_at",
            "created_at",
            "is_overdue",
        ]
