from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import ActivityType, Module


class ActivityTypeSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    is_demo = serializers.SerializerMethodField()

    class Meta:
        model = ActivityType
        fields = ["code", "name_ar", "name_en", "description_ar", "is_demo"]

    def get_is_demo(self, obj):
        """نشاط مثال (كالمطعم) — للتوضيح لا للاستخدام المحاسبي."""
        from .registry import ACTIVITIES

        return bool(next((a.get("is_demo") for a in ACTIVITIES if a["code"] == obj.code), False))


class ModuleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    activity_code = serializers.CharField(source="activity.code", read_only=True)
    is_active = serializers.SerializerMethodField()
    is_demo = serializers.SerializerMethodField()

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
            "is_demo",
        ]

    def get_is_demo(self, obj):
        """موديول مثال (بيانات أساسية بلا قيود محاسبية) — من MODULE_META."""
        from .registry import REGISTRY_BY_CODE

        return bool(REGISTRY_BY_CODE.get(obj.code, {}).get("is_demo", False))

    def get_is_active(self, obj):
        company = self.context.get("company")
        if company is None:
            return False
        return obj.company_activations.filter(company=company, is_active=True).exists()
