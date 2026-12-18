"""مسلسلات المخازن ومواقع التخزين."""

from decimal import Decimal

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import StorageLocation, Warehouse, WarehouseTransfer, WarehouseTransferLine


class WarehouseSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    locations_count = serializers.SerializerMethodField()

    class Meta:
        model = Warehouse
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "code",
            "name",
            "is_transit",
            "is_default",
            "is_active",
            "address",
            "notes",
            "locations_count",
            "created_at",
        ]
        read_only_fields = ["company", "created_at", "is_default"]
        # is_default للقراءة فقط: الافتراضي يُعيَّن بأكشن set-default
        # (أو تلقائيًا لأول مخزن نشط في الفرع) — كتابته من الـAPI كانت
        # تتجاوز الأكشن وتلغى افتراضية غيره بحفظ عادي.
        # الفرع يُملأ من الفرع النشط عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def get_locations_count(self, obj):
        return obj.locations.count()

    def create(self, validated_data):
        # أول مخزن نشط في الفرع يصبح افتراضيه تلقائيًا — وإلا بقي
        # الفرع بلا افتراضي فلا تُرحَّل فواتيره رغم وجود مخزون.
        # التعيين عبر الخدمة لا بضبط الحقل مباشرة: الخدمة تتبنّى
        # أرصدة الفرع القديمة بلا مخزن، وضبط الحقل وحده كان يتركها
        # معلّقة حتى أول حركة مخزون.
        branch = validated_data.get("branch")
        validated_data.pop("is_default", None)
        warehouse = super().create(validated_data)
        if (
            branch is not None
            and warehouse.is_active
            and not Warehouse.objects.filter(branch=branch, is_default=True, is_active=True)
            .exclude(pk=warehouse.pk)
            .exists()
        ):
            from .services import set_default_warehouse

            set_default_warehouse(warehouse)
        return warehouse

    def validate(self, attrs):
        code = attrs.get("code", getattr(self.instance, "code", None))
        company = self.context.get("company")
        if company is None and self.instance is not None:
            company = self.instance.company
        if company is not None and code:
            qs = Warehouse.objects.filter(company=company, code=code)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({"code": "يوجد مخزن بهذا الكود في الشركة."})
        return attrs


class WarehouseLookupSerializer(serializers.ModelSerializer):
    """قراءة خفيفة للمخازن: الكود والاسم والفرع فقط.

    تُستخدم لاختيار وجهة تحويل بين فرعين: مستخدم محدود بفرع يرى اسم
    مخزن الفرع الآخر ليختاره وجهةً، بلا أرصدة ولا مواقع ولا تفاصيل.
    """

    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = Warehouse
        fields = ["id", "code", "name", "branch", "branch_name"]
        read_only_fields = fields


class StorageLocationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    parent_name = serializers.CharField(source="parent.name", read_only=True)
    full_path = serializers.CharField(read_only=True)

    class Meta:
        model = StorageLocation
        fields = [
            "id",
            "company",
            "warehouse",
            "warehouse_name",
            "parent",
            "parent_name",
            "code",
            "name",
            "kind",
            "is_active",
            "full_path",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    def validate(self, attrs):
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        parent = attrs.get("parent", getattr(self.instance, "parent", None))
        company = self.context.get("company")
        if company is None and self.instance is not None:
            company = self.instance.company
        # WH-NEW-03: شركة الموقع = شركة المخزن (إنشاءً وتعديلًا) —
        # الشركة تُحقن من الـView فلا يكفي فحص الأب وحده.
        if warehouse is not None and company is not None and warehouse.company_id != company.pk:
            raise serializers.ValidationError({"warehouse": "المخزن ينتمي إلى شركة أخرى."})
        if parent is not None and warehouse is not None and parent.company_id != warehouse.company_id:
            raise serializers.ValidationError({"parent": "الموقع الأب ينتمي إلى شركة أخرى."})
        if warehouse is not None and parent is not None:
            if parent.warehouse_id != warehouse.pk:
                raise serializers.ValidationError({"parent": "الموقع الأب ينتمي إلى مخزن آخر."})
            if self.instance is not None and parent.pk == self.instance.pk:
                raise serializers.ValidationError({"parent": "الموقع لا يمكن أن يكون أبًا لنفسه."})
        return attrs


class WarehouseTransferLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = WarehouseTransferLine
        fields = [
            "id",
            "product",
            "product_name",
            "quantity",
            "unit_cost",
            "reverses_line",
            "batch",
            "serial_numbers",
        ]
        read_only_fields = ["unit_cost", "reverses_line"]

    def validate(self, attrs):
        """بند التحويل يُفحص عند الحفظ لا عند الترحيل: كمية موجبة،
        تشغيلة تابعة لنفس الصنف والشركة، وسيريالات بعدد الكمية.

        بلا هذا الفحص تُحفظ المسودة ببيانات فاسدة، ويأتي الرفض وقت
        الترحيل برسالة لا تدل على البند ولا على سببه.
        """
        product = attrs.get("product", getattr(self.instance, "product", None))
        quantity = attrs.get("quantity", getattr(self.instance, "quantity", None))
        batch = attrs.get("batch", getattr(self.instance, "batch", None))
        serials = attrs.get("serial_numbers", getattr(self.instance, "serial_numbers", [])) or []
        if quantity is not None and quantity <= 0:
            raise serializers.ValidationError({"quantity": "الكمية يجب أن تكون أكبر من صفر."})
        if batch is not None and product is not None:
            if batch.product_id != product.pk:
                raise serializers.ValidationError({"batch": "التشغيلة لا تتبع الصنف المحدد في البند."})
            if batch.company_id != product.company_id:
                raise serializers.ValidationError({"batch": "التشغيلة من شركة أخرى."})
        if serials:
            if not isinstance(serials, list):
                raise serializers.ValidationError({"serial_numbers": "أرقام السيريال تُرسل كقائمة."})
            numbers = [str(number).strip() for number in serials]
            if any(not number for number in numbers):
                raise serializers.ValidationError({"serial_numbers": "أرقام السيريال لا تكون فارغة."})
            if len(set(numbers)) != len(numbers):
                raise serializers.ValidationError({"serial_numbers": "أرقام السيريال مكررة في البند."})
            if quantity is not None and Decimal(len(numbers)) != quantity:
                raise serializers.ValidationError(
                    {
                        "serial_numbers": (
                            f"عدد السيريال ({len(numbers)}) لا يساوي كمية البند ({quantity}) — "
                            "صحّح العدد أو الكمية قبل الحفظ."
                        )
                    }
                )
        return attrs


class WarehouseTransferReverseLineSerializer(serializers.Serializer):
    line = serializers.IntegerField(min_value=1)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.001"))


class WarehouseTransferReverseSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lines = WarehouseTransferReverseLineSerializer(many=True, required=False, allow_empty=False)

    def validate_lines(self, lines):
        if len({row["line"] for row in lines}) != len(lines):
            raise serializers.ValidationError("لا تكرر نفس بند التحويل في طلب الإرجاع.")
        return lines


class WarehouseTransferSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = WarehouseTransferLineSerializer(many=True)
    from_warehouse_name = serializers.CharField(source="from_warehouse.name", read_only=True)
    to_warehouse_name = serializers.CharField(source="to_warehouse.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    # التحويل العكسي: الشاشة تخفي زر العكس بعد العكس وتُظهر رقم المستند
    # العكسي بدل أن يضغط المستخدم زرًا يرفضه الخادم دائمًا.
    reversal_number = serializers.SerializerMethodField()
    is_reversed = serializers.SerializerMethodField()
    is_partially_reversed = serializers.SerializerMethodField()

    class Meta:
        model = WarehouseTransfer
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "from_warehouse",
            "from_warehouse_name",
            "to_warehouse",
            "to_warehouse_name",
            "number",
            "transfer_date",
            "status",
            "notes",
            "lines",
            "reverses",
            "reversal_number",
            "is_reversed",
            "is_partially_reversed",
            "created_at",
        ]
        read_only_fields = ["company", "number", "status", "reverses", "created_at"]
        extra_kwargs = {"branch": {"required": False}}

    def validate(self, attrs):
        from_w = attrs.get("from_warehouse", getattr(self.instance, "from_warehouse", None))
        to_w = attrs.get("to_warehouse", getattr(self.instance, "to_warehouse", None))
        if from_w is not None and to_w is not None and from_w.pk == to_w.pk:
            raise serializers.ValidationError("مخزن المصدر والوجهة هما نفس المخزن.")
        # حدود الشركة: الفرع لا يُفحص هنا عن قصد (التحويل بين
        # فرعين مشروع)، الممنوع مخزن من شركة أخرى.
        company = self._company()
        for warehouse in (from_w, to_w):
            if warehouse is not None and company is not None and warehouse.company_id != company.pk:
                raise serializers.ValidationError("المخزن من شركة أخرى.")
        return attrs

    def get_reversal_number(self, obj):
        reversals = [row for row in obj.reversals.all() if row.status == WarehouseTransfer.Status.POSTED]
        return reversals[0].number if reversals else None

    def get_is_reversed(self, obj):
        reversals = [
            row
            for doc in obj.reversals.all()
            if doc.status == WarehouseTransfer.Status.POSTED
            for row in doc.lines.all()
        ]
        if any(row.reverses_line_id is None for row in reversals):
            return True  # مستندات العكس القديمة كانت كاملة فقط.
        return bool(reversals) and sum(row.quantity for row in reversals) == sum(
            line.quantity for line in obj.lines.all()
        )

    def get_is_partially_reversed(self, obj):
        return any(
            doc.status == WarehouseTransfer.Status.POSTED for doc in obj.reversals.all()
        ) and not self.get_is_reversed(obj)

    def create(self, validated_data):
        lines_data = validated_data.pop("lines", [])
        # بلا رقم: الرقم يُمنح لحظة الترحيل (warehouses.services.post_warehouse_transfer).
        transfer = WarehouseTransfer.objects.create(number="", **validated_data)
        for line_data in lines_data:
            WarehouseTransferLine.objects.create(transfer=transfer, **line_data)
        return transfer

    def update(self, instance, validated_data):
        if instance.status != WarehouseTransfer.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل تحويل ليس مسودة.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if lines_data is not None:
            instance.lines.all().delete()
            for line_data in lines_data:
                WarehouseTransferLine.objects.create(transfer=instance, **line_data)
        return instance
