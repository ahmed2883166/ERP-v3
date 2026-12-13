from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin, OptionalTextFieldsMixin

from core.permissions import company_from_request

from .models import TreasuryAccount, TreasuryFxTransaction, TreasuryTransaction, TreasuryTransfer
from .services import TreasuryLinkError, validate_treasury_account_links, validate_treasury_account_relink


class TreasuryAccountSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = TreasuryAccount
        fields = [
            "id",
            "company",
            "name",
            "kind",
            "kind_display",
            "account",
            "currency",
            "branch",
            "branch_name",
            "opening_balance",
            "current_balance",
            "is_active",
        ]
        read_only_fields = ["company", "current_balance"]

    def validate(self, attrs):
        instance = self.instance
        if instance is not None and "opening_balance" in attrs and attrs["opening_balance"] != instance.opening_balance:
            raise serializers.ValidationError(
                {"opening_balance": "الرصيد الافتتاحي مرحّل بقيد ولا يُعدَّل — استخدم حركة خزينة أو قيدًا."}
            )
        company = instance.company if instance is not None else None
        if company is None:
            request = self.context.get("request")
            if request is not None:
                try:
                    company = company_from_request(request)
                except AttributeError:
                    company = getattr(getattr(request, "user", None), "company", None)
        if company is not None:
            kind = attrs.get("kind", instance.kind if instance else TreasuryAccount.Kind.CASH)
            account = attrs.get("account", instance.account if instance else None)
            branch = attrs.get("branch", instance.branch if instance else None)
            try:
                validate_treasury_account_links(
                    company=company, kind=kind, account=account, branch=branch, instance=instance
                )
                if instance is not None and "account" in attrs:
                    validate_treasury_account_relink(instance=instance, account=attrs["account"])
            except TreasuryLinkError as exc:
                raise serializers.ValidationError({exc.field: str(exc)}) from exc
        return attrs


class TreasuryTransactionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    counterpart_name = serializers.CharField(source="counterpart_account.name_ar", read_only=True)

    class Meta:
        model = TreasuryTransaction
        fields = [
            "id",
            "company",
            "treasury_account",
            "treasury_account_name",
            "kind",
            "amount",
            "transaction_date",
            "description",
            "counterpart_account",
            "counterpart_name",
            "journal_entry",
            "created_at",
        ]
        read_only_fields = ["company", "journal_entry", "created_at"]

    def validate(self, attrs):
        treasury_account = attrs.get("treasury_account", getattr(self.instance, "treasury_account", None))
        counterpart = attrs.get("counterpart_account")
        if treasury_account is not None and counterpart is not None and counterpart.pk == treasury_account.account_id:
            raise serializers.ValidationError(
                {
                    "counterpart_account": "الحساب المقابل لا يكون حساب دليل الخزينة نفسه — "
                    "القيد يطلع مدينًا ودائنًا على الحساب نفسه بينما الرصيد التشغيلي يتحرك."
                }
            )
        return attrs


class TreasuryTransferSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    from_account_name = serializers.CharField(source="from_account.name", read_only=True)
    to_account_name = serializers.CharField(source="to_account.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = TreasuryTransfer
        fields = [
            "id",
            "company",
            "from_account",
            "from_account_name",
            "to_account",
            "to_account_name",
            "amount",
            "transfer_date",
            "description",
            "status",
            "status_display",
            "journal_entry",
            "reversal_entry",
            "created_at",
        ]
        read_only_fields = ["company", "status", "journal_entry", "reversal_entry", "created_at"]


class TreasuryFxTransactionSerializer(OptionalTextFieldsMixin, serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    counterpart_account_name = serializers.CharField(source="counterpart_account.name_ar", read_only=True)

    class Meta:
        model = TreasuryFxTransaction
        fields = [
            "id",
            "company",
            "treasury_account",
            "treasury_account_name",
            "kind",
            "kind_display",
            "currency",
            "currency_code",
            "amount_fc",
            "exchange_rate",
            "base_amount",
            "transaction_date",
            "description",
            "counterpart_account",
            "counterpart_account_name",
            "status",
            "status_display",
            "treasury_transaction",
            "reversal_transaction",
        ]
        read_only_fields = [
            "company",
            "base_amount",
            "status",
            "treasury_transaction",
            "reversal_transaction",
        ]
