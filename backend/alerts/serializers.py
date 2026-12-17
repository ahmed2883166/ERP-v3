from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import TaxFilingRecord, TaxFilingSetting


class TaxFilingSettingSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # مدى صريح على مستوى الواجهة: رسالة 400 مفهومة بدل قلم صامت في الحساب.
    due_day = serializers.IntegerField(min_value=1, max_value=28, required=False)

    class Meta:
        model = TaxFilingSetting
        fields = ["id", "company", "frequency", "due_day", "enabled", "updated_at"]
        read_only_fields = ["company", "updated_at"]


class TaxFilingRecordSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    filed_by_name = serializers.CharField(source="filed_by.username", read_only=True, default="")

    class Meta:
        model = TaxFilingRecord
        fields = [
            "id",
            "company",
            "period_key",
            "period_start",
            "period_end",
            "due_date",
            "filed_at",
            "filed_by",
            "filed_by_name",
            "notes",
        ]
        read_only_fields = ["company", "filed_at", "filed_by"]
