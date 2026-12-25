from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from core.models import Currency

from .models import ExchangeRate, FxInvoiceRevaluation


class CurrencySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ["id", "code", "name_ar", "name_en", "symbol"]


class ExchangeRateSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    currency_name = serializers.CharField(source="currency.name_ar", read_only=True)

    rate = serializers.DecimalField(
        max_digits=14,
        decimal_places=6,
        min_value=Decimal("0.000001"),
        error_messages={"min_value": "سعر الصرف يجب أن يكون أكبر من صفر."},
    )

    class Meta:
        model = ExchangeRate
        fields = ["id", "company", "currency", "currency_code", "currency_name", "rate_date", "rate", "created_at"]
        read_only_fields = ["company", "created_at"]

    def validate(self, attrs):
        """تكرار (شركة، عملة، تاريخ) يرد 400 لا 500.

        القيد في قاعدة البيانات لا يولّد فحصًا في DRF لأن `company` للقراءة
        فقط، فالتكرار كان يصل للحفظ ويرمي IntegrityError.
        """
        attrs = super().validate(attrs)
        company = self._company()
        currency = attrs.get("currency") or getattr(self.instance, "currency", None)
        rate_date = attrs.get("rate_date") or getattr(self.instance, "rate_date", None)
        if company is not None and currency is not None and rate_date is not None:
            existing = ExchangeRate.objects.filter(company=company, currency=currency, rate_date=rate_date)
            if self.instance is not None and self.instance.pk is not None:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError(
                    {"rate_date": "يوجد سعر صرف مسجَّل لهذه العملة في هذا التاريخ — عدّله بدلًا من إضافة سطر جديد."}
                )
        return attrs


class FxInvoiceRevaluationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    invoice_number = serializers.SerializerMethodField()
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    reversal_journal_number = serializers.CharField(source="reversal_journal.number", read_only=True, default=None)

    class Meta:
        model = FxInvoiceRevaluation
        fields = [
            "id",
            "company",
            "currency",
            "currency_code",
            "invoice_kind",
            "sales_invoice",
            "purchase_invoice",
            "shipment",
            "invoice_number",
            "as_of_date",
            "rate",
            "remaining_fc",
            "carrying_base_before",
            "target_base",
            "difference",
            "cumulative_difference",
            "journal_entry",
            "journal_number",
            "reversal_journal",
            "reversal_journal_number",
            "status",
            "created_at",
        ]
        read_only_fields = fields

    def get_invoice_number(self, obj):
        if obj.shipment_id:
            return obj.shipment.display_number
        inv = obj.sales_invoice or obj.purchase_invoice
        return inv.number if inv else None
