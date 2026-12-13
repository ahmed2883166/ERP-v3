from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import MenuItem, RestaurantOrder


class MenuItemSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    price = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        min_value=Decimal("0"),
        error_messages={"min_value": "سعر الصنف لا يكون سالبًا."},
    )

    class Meta:
        model = MenuItem
        fields = ["id", "company", "name", "category", "price", "is_available"]
        read_only_fields = ["company"]


class RestaurantOrderSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    total_amount = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        min_value=Decimal("0"),
        error_messages={"min_value": "إجمالي الطلب لا يكون سالبًا."},
    )

    # علامة صريحة في كل استجابة: هذا موديول مثال، وطلب الطاولة لا يُنشئ
    # قيدًا محاسبيًا (الحالة PAID حالة طلب فقط، لا ترحيل لدفتر الأستاذ).
    is_demo = serializers.SerializerMethodField()
    accounting_note = serializers.SerializerMethodField()
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)

    class Meta:
        model = RestaurantOrder
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "table_number",
            "status",
            "total_amount",
            "notes",
            "created_at",
            "is_demo",
            "accounting_note",
        ]
        read_only_fields = ["company", "created_at", "is_demo", "accounting_note"]

    def get_is_demo(self, obj):
        return True

    def get_accounting_note(self, obj):
        return (
            "موديول مثال: الإجمالي مكتوب يدويًا بلا بنود. عند تحويل الطلب إلى "
            "«مدفوع» يُنشأ قبض خزينة للفرع بقيده (مدين الخزينة / دائن إيرادات "
            "المبيعات 4000) مرة واحدة، بلا ضريبة لأن الطلب بلا بنود."
        )
