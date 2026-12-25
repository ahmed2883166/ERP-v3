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
    # اسم الصنف للقراءة: الشاشة كانت تعرض «صنف #١» من رقم الصنف وحده
    # فيضعف مراجعة الطلب (بند ٤٦).
    menu_item_name = serializers.CharField(source="menu_item.name", read_only=True, default=None)

    class Meta:
        model = RestaurantOrderLine
        fields = [
            "id",
            "menu_item",
            "menu_item_name",
            "description",
            "quantity",
            "unit_price",
            "price_override_reason",
            "tax_rate",
            "returned_quantity",
            "line_subtotal",
            "line_tax",
        ]
        read_only_fields = ["returned_quantity", "line_subtotal", "line_tax", "menu_item_name"]

    def validate(self, attrs):
        # RES-6: السعر والتوفر من القائمة لا من العميل. الحارس نفسه في
        # services.assert_line_price_allowed (يُستدعى من كل مسار إنشاء).
        from .services import RestaurantLinePriceError, assert_line_price_allowed

        item = attrs.get("menu_item") or getattr(self.instance, "menu_item", None)
        unit_price = attrs.get("unit_price", getattr(self.instance, "unit_price", Decimal("0")))
        reason = attrs.get("price_override_reason", getattr(self.instance, "price_override_reason", ""))
        try:
            assert_line_price_allowed(item, unit_price, reason)
        except RestaurantLinePriceError as exc:
            raise serializers.ValidationError({"unit_price": str(exc)}) from exc
        return attrs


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
            "payment_method",
            "commission_amount",
            "payment_treasury",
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

    def validate(self, attrs):
        attrs = super().validate(attrs)
        commission = attrs.get("commission_amount", getattr(self.instance, "commission_amount", Decimal("0")))
        if commission is not None and commission < 0:
            raise serializers.ValidationError({"commission_amount": "العمولة لا تكون سالبة."})
        # طلب مدفوع قبضه مرحّل بوسيلته وعمولته وخزينته — لا تعديل بعد الدفع.
        if self.instance is not None and self.instance.status == RestaurantOrder.Status.PAID:
            for field in ("payment_method", "commission_amount", "payment_treasury"):
                if field in attrs and attrs[field] != getattr(self.instance, field):
                    raise serializers.ValidationError({field: "طلب مدفوع — لا تُعدَّل وسيلة دفعه أو عمولته."})
        return attrs

    def _replace_lines(self, order, lines):
        if lines is None:
            return
        order.lines.all().delete()
        from .services import RestaurantLinePriceError, assert_line_price_allowed

        for row in lines:
            # RES-6: الحارس هنا أيضًا حتى لا يعتمد على validate وحده —
            # أي كتابة بنود من هذا السيريالايزر تمرّ من نفس القاعدة.
            try:
                assert_line_price_allowed(
                    row.get("menu_item"),
                    row.get("unit_price") or Decimal("0"),
                    row.get("price_override_reason") or "",
                )
            except RestaurantLinePriceError as exc:
                raise serializers.ValidationError({"lines": str(exc)}) from exc
            RestaurantOrderLine.objects.create(
                order=order,
                menu_item=row.get("menu_item"),
                description=row.get("description") or "",
                quantity=row.get("quantity") or Decimal("1"),
                unit_price=row.get("unit_price") or Decimal("0"),
                price_override_reason=row.get("price_override_reason") or "",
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
