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
        # `is_core` يُقرأ ولا يُكتب: تعديله من أي واجهة يفتح الوحدة لكل
        # الشركات فورًا (يعدّي حارس التعطيل)، ومصدره سجل الكود وحده.
        read_only_fields = ("is_core",)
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
        # مجموعة الموديولات المفعّلة تُحسب مرة واحدة للقائمة: استعلام لكل
        # موديول كان ٣٩ استعلامًا لشاشة واحدة.
        active_module_ids = self.context.get("active_module_ids")
        if active_module_ids is not None:
            return obj.pk in active_module_ids
        return obj.company_activations.filter(company=company, is_active=True).exists()

    def to_representation(self, instance):
        """بنود القائمة ببلد الشركة فقط.

        شاشة إدارة الموديولات تعرض بنود كل موديول؛ بلا هذه التصفية كان
        بند كضريبة الزكاة يُعرَض لشركة مصر في شاشة التفعيل برغم أن
        القائمة الجانبية لا تُظهره لها.
        """
        data = super().to_representation(instance)
        company = self.context.get("company")
        if company is not None and isinstance(data.get("menus"), list):
            from core.activity_scope import visible_menus_for_company

            data["menus"] = visible_menus_for_company(company, data["menus"], activities=self.context.get("activities"))
        return data
