from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import MenuItem, RestaurantOrder, RestaurantOrderLine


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


class RestaurantOrderLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """بند طلب: الكمية والسعر ونسبة الضريبة، والإجمالي والضريبة محسوبان للقراءة."""

    quantity = serializers.DecimalField(
        max_digits=12,
        decimal_places=3,
        min_value=Decimal("0.001"),
        error_messages={"min_value": "كمية البند يجب أن تكون أكبر من صفر."},
    )
    unit_price = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        min_value=Decimal("0"),
        error_messages={"min_value": "سعر الوحدة لا يكون سالبًا."},
    )
    tax_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        error_messages={"min_value": "نسبة الضريبة لا تكون سالبة.", "max_value": "نسبة الضريبة لا تتجاوز 100%."},
    )
    line_subtotal = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    line_tax = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = RestaurantOrderLine
        fields = [
            "id",
            "menu_item",
            "description",
            "quantity",
            "unit_price",
            "tax_rate",
            "returned_quantity",
            "line_subtotal",
            "line_tax",
        ]
        read_only_fields = ["returned_quantity", "line_subtotal", "line_tax"]


class RestaurantOrderSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    total_amount = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        min_value=Decimal("0"),
        required=False,
        error_messages={"min_value": "إجمالي الطلب لا يكون سالبًا."},
    )
    subtotal = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    tax_total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    lines = RestaurantOrderLineSerializer(many=True, required=False)
    returns = serializers.SerializerMethodField()
    # علامة صريحة في كل استجابة: الموديول نشاط حقيقي (is_demo=False في
    # MODULE_META)، و«مدفوع» يرحّل قبضًا وقيده فعليًا (إيراد + ضريبة بنود)،
    # والمرتجع يعكس نصيبه — والملاحظة تشرح ذلك للمستخدم.
    is_demo = serializers.SerializerMethodField()
    accounting_note = serializers.SerializerMethodField()
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)
    # اسم خزينة القبض: الشاشة تعرض «الخزينة اللي قبضت» من نفس الطلب.
    treasury_account_name = serializers.SerializerMethodField()

    class Meta:
        model = RestaurantOrder
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "table_number",
            "status",
            "lines",
            "subtotal",
            "tax_total",
            "total_amount",
            "returns",
            "cancelled_at",
            "cancellation_reason",
            "treasury_account_name",
            "notes",
            "created_at",
            "is_demo",
            "accounting_note",
        ]
        read_only_fields = [
            "company",
            "created_at",
            "is_demo",
            "accounting_note",
            "returns",
            "cancelled_at",
            "cancellation_reason",
            "treasury_account_name",
        ]

    def get_returns(self, obj):
        return [
            {
                "id": document.pk,
                "return_date": str(document.return_date),
                "subtotal": str(document.subtotal),
                "tax_total": str(document.tax_total),
                "total": str(document.total),
                "reason": document.reason,
            }
            for document in obj.returns.all()
        ]

    def get_treasury_account_name(self, obj):
        transaction = obj.treasury_transaction
        if transaction is None:
            return None
        return transaction.treasury_account.name

    def get_is_demo(self, obj):
        # المطعم موديول حقيقي: طلب مدفوع يرحّل قبض خزينة وضريبة 2100 في
        # الدفاتر (قرار ١٧/١٢ + قرار ٢٠/١٢). كان الحقل True فيتناقض مع
        # MODULE_META ويوحي للعميل أن أرقامه توضيحية.
        return False

    def get_accounting_note(self, obj):
        return (
            "عند تحويل الطلب إلى «مدفوع» يُنشأ قبض خزينة بقيده مرة واحدة: مدين خزينة فرع الطلب / "
            "دائن 4000 بالإجمالي قبل الضريبة / دائن 2100 بضريبة البنود. الطلب بلا فرع لا يُقبض له. "
            "المرتجع الجزئي يعكس نصيب البنود المرتجعة من نفس الخزينة."
        )

    def _replace_lines(self, order, lines):
        if lines is None:
            return
        order.lines.all().delete()
        for row in lines:
            RestaurantOrderLine.objects.create(
                order=order,
                menu_item=row.get("menu_item"),
                description=row.get("description") or "",
                quantity=row.get("quantity") or Decimal("1"),
                unit_price=row.get("unit_price") or Decimal("0"),
                tax_rate=row.get("tax_rate") or Decimal("0"),
            )
        self._refresh_totals(order)

    def _refresh_totals(self, order):
        from .services import order_totals

        subtotal, tax = order_totals(order)
        order.subtotal = subtotal
        order.tax_total = tax
        order.total_amount = subtotal + tax
        order.save(update_fields=["subtotal", "tax_total", "total_amount"])

    def create(self, validated_data):
        lines = validated_data.pop("lines", None)
        order = super().create(validated_data)
        if lines is not None:
            self._replace_lines(order, lines)
        return order

    def update(self, instance, validated_data):
        lines = validated_data.pop("lines", None)
        order = super().update(instance, validated_data)
        self._replace_lines(order, lines)
        return order
