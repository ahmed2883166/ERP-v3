from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import ActivityType, Module


class ActivityTypeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = ActivityType
        fields = ["code", "name_ar", "name_en", "description_ar"]


class ModuleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    activity_code = serializers.CharField(source="activity.code", read_only=True)
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = Module
        fields = [
            "code",
            "name_ar",
            "name_en",
            "activity",
            "activity_code",
            "version",
            "description_ar",
            "is_core",
            "dependencies",
            "menus",
            "is_available",
            "is_active",
        ]

    def get_is_active(self, obj):
        company = self.context.get("company")
        if company is None:
            return False
        return obj.company_activations.filter(company=company, is_active=True).exists()
