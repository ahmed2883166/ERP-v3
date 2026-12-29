"""مسلسلات الاستيراد والتصدير — الشركة من الطلب، والفرع داخل نطاق المستخدم."""

from decimal import Decimal

from rest_framework import serializers

from core.permissions import default_branch_for_create
from core.serializers import CompanyScopedRelatedFieldsMixin, DisplayNumberMixin
from retail.models import Product

from .models import (
    AccruedCostSettlement,
    CustomsDeclaration,
    LetterOfCredit,
    Shipment,
    ShipmentCost,
    ShipmentLine,
    ShipmentSale,
    ShipmentSaleLine,
)


def _company(serializer, attrs):
    if serializer.instance is not None:
        return serializer.instance.company
    if attrs.get("company") is not None:
        return attrs["company"]
    request = serializer.context.get("request")
    return getattr(getattr(request, "user", None), "company", None)


def _non_negative(**kwargs):
    return serializers.DecimalField(
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "القيمة لا تكون سالبة."},
        **kwargs,
    )


def _assert_shipment_branch(serializer, shipment):
    """بند/تكلفة فرعها فرع شحنتها: مستخدم محدود بفرع لا يضيف بندًا لشحنة فرع آخر.

    التصفية في القائمة تمنع القراءة والتعديل، لكن الإنشاء يمرّ بـPOST على
    معرّف شحنة — بلا هذا الحارس يضيف مستخدم فرع بندًا (أو تكلفة) لشحنة
    فرع لا يخصه فتتغير تكلفتها الواقعة وهو لا يراها.
    """
    from core.permissions import branch_from_request, can_view_all_branches

    request = serializer.context.get("request")
    if request is None:
        return
    branch = branch_from_request(request)
    if branch is None or shipment is None or shipment.branch_id in (None, branch.pk):
        return
    if can_view_all_branches(getattr(request, "user", None), shipment.company):
        return
    raise serializers.ValidationError({"shipment": "الشحنة من فرع آخر — البند يخص شحنات فرعك."})


def _assert_shipment_branch(serializer, shipment):
    """مستند تابع فرعه فرع شحنته: مستخدم محدود بفرع لا يمسّ مستند فرع آخر."""
    from core.permissions import branch_from_request, can_view_all_branches

    request = serializer.context.get("request")
    if request is None:
        return
    branch = branch_from_request(request)
    if branch is None or shipment is None or shipment.branch_id in (None, branch.pk):
        return
    if can_view_all_branches(getattr(request, "user", None), shipment.company):
        return
    raise serializers.ValidationError({"shipment": "الشحنة من فرع آخر — المستند يخص شحنات فرعك."})


class ShipmentLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    unit_price = _non_negative(max_digits=16, decimal_places=2)
    quantity = serializers.DecimalField(
        max_digits=14,
        decimal_places=3,
        required=False,
        min_value=Decimal("0.001"),
        error_messages={"min_value": "كمية البند يجب أن تكون أكبر من صفر."},
    )
    sold_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    remaining_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    batch_number = serializers.CharField(
        max_length=64,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
    )

    class Meta:
        model = ShipmentLine
        fields = [
            "id",
            "shipment",
            "product",
            "product_name",
            "description",
            "quantity",
            "unit_price",
            "serial_numbers",
            "batch_number",
            "production_date",
            "expiry_date",
            "line_total_fc",
            "line_total_egp",
            "allocated_cost",
            "landed_unit_cost",
            "landed_total",
            "sold_quantity",
            "remaining_quantity",
            "delivered_quantity",
            "delivered_cost_total",
        ]
        read_only_fields = [
            "delivered_quantity",
            "delivered_cost_total",
            "line_total_fc",
            "line_total_egp",
            "allocated_cost",
            "landed_unit_cost",
            "landed_total",
        ]
        # حقول التشغيلة لا تظهر إلا للأصناف المتتبعة: تلميح الصنف يقول
        # ذلك قبل الحفظ، والتلميح القديم كان يعلن عدم الدعم كليًا.
        extra_kwargs = {
            "product": {
                "help_text": (
                    "الأصناف المتتبعة بالتشغيلة تُدخل رقم تشغيلتها وتاريخ صلاحيتها في البند، "
                    "فيُنشأ رصيد التشغيلة عند الاستلام. الأصناف العادية تترك حقول التشغيلة فارغة."
                )
            }
        }

    def validate(self, attrs):
        attrs = super().validate(attrs)
        shipment = attrs.get("shipment", getattr(self.instance, "shipment", None))
        product = attrs.get("product", getattr(self.instance, "product", None))
        if shipment is None:
            raise serializers.ValidationError({"shipment": "اختر الشحنة."})
        _assert_shipment_branch(self, shipment)
        if shipment.received_at is not None:
            raise serializers.ValidationError("بنود شحنة مستلمة لا تُعدّل — صحّح بتسوية مخزون.")
        if shipment.status != Shipment.Status.DRAFT:
            raise serializers.ValidationError("بنود الشحنة تُعدّل في المسودة فقط.")
        if product is not None and product.company_id != shipment.company_id:
            raise serializers.ValidationError({"product": "الصنف يجب أن يتبع نفس شركة الشحنة."})
        self._validate_batch_fields(attrs, product)
        return attrs

    def _validate_batch_fields(self, attrs, product):
        """بيانات التشغيلة تخص الأصناف المتتبعة وحدها، وكاملة لها.

        بند ناقص البيانات يُرفض هنا برسالة تسمّي الصنف والناقص بعينه، فلا
        يبني المستخدم الشحنة كلها ثم يُرفض الاستلام. الصنف غير المتتبّع
        برقم تشغيلة مكتوب رفض أيضًا: بيانات تتبع لصنف لا يتتبع تُربك الجرد
        وتُوهم بتتبع غير موجود.
        """
        if product is None:
            return
        instance = self.instance
        batch_number = (attrs.get("batch_number", getattr(instance, "batch_number", "")) or "").strip()
        production_date = attrs.get("production_date", getattr(instance, "production_date", None))
        expiry_date = attrs.get("expiry_date", getattr(instance, "expiry_date", None))
        if production_date and expiry_date and production_date > expiry_date:
            raise serializers.ValidationError({"expiry_date": "تاريخ الصلاحية لا يكون قبل تاريخ الإنتاج."})
        if product.tracking_mode == Product.TrackingMode.BATCH:
            if not batch_number:
                raise serializers.ValidationError(
                    {"batch_number": f"الصنف «{product.name}» متتبّع بالتشغيلة — أدخل رقم التشغيلة."}
                )
            if expiry_date is None:
                raise serializers.ValidationError(
                    {"expiry_date": f"الصنف «{product.name}» متتبّع بالتشغيلة — أدخل تاريخ الصلاحية."}
                )
            return
        if batch_number or production_date or expiry_date:
            raise serializers.ValidationError(
                {
                    "batch_number": (
                        f"الصنف «{product.name}» غير متتبّع بالتشغيلة — اترك رقم التشغيلة وتواريخها فارغة، "
                        "أو فعّل تتبع التشغيلة على الصنف أولًا."
                    )
                }
            )

    def create(self, validated_data):
        line = super().create(validated_data)
        line.recalculate(save=True)
        return line

    def update(self, instance, validated_data):
        line = super().update(instance, validated_data)
        line.recalculate(save=True)
        return line


class _CompanyScopedFieldsMixin:
    """تضييق المفاتيح المرجعية إلى شركة الطلب — بلا رفض الحقول غير المعروفة.

    `CompanyScopedRelatedFieldsMixin` الكاملة تضيّق وتضيف رفض أي حقل غير
    معروف في الجسم؛ مسلسلات الموديل دي بتستقبل أجسام الشاشات مباشرة، فأي
    حقل زائد كان يتحوّل ٤٠٠ بعد ما كان يمرّ. هنا التضييق وحده.
    """

    def get_fields(self):
        fields = super().get_fields()
        from core.serializers import CompanyScopedRelatedFieldsMixin

        company = CompanyScopedRelatedFieldsMixin._company(self)
        if company is None:
            return fields
        for field in fields.values():
            target = getattr(field, "child_relation", field)
            queryset = getattr(target, "queryset", None)
            if queryset is None or not hasattr(queryset.model, "company"):
                continue
            target.queryset = queryset.filter(company=company)
        return fields


class ShipmentCostSerializer(_CompanyScopedFieldsMixin, serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    amount = _non_negative(max_digits=16, decimal_places=2)

    class Meta:
        model = ShipmentCost
        fields = ["id", "shipment", "kind", "kind_display", "amount", "reference", "note"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        shipment = attrs.get("shipment", getattr(self.instance, "shipment", None))
        if shipment is None:
            raise serializers.ValidationError({"shipment": "اختر الشحنة."})
        _assert_shipment_branch(self, shipment)
        # بند ٣٩: تكلفة وصول تصل بعد الاستلام (شحن/جمارك/مخلّص) تُضاف كبند
        # جديد ثم يُرحَّل فرق القيمة بـpost-value-delta. قفل **التعديل**
        # يبقى: تعديل بند قائم بعد الاستلام يغيّر تكلفة رُحّلت فعلًا بلا
        # مستند. الحذف مقفول في العرض.
        if shipment.received_at is not None and self.instance is not None:
            raise serializers.ValidationError(
                "تكلفة شحنة مستلمة لا تُعدّل — أضف بند تكلفة جديدًا ثم رحّل فرق القيمة (post-value-delta)."
            )
        # FT-FT7: فواتير الشحن والجمارك تصل أثناء الشحن وقبل الاستلام، فقفل
        # بنود التكلفة على المسودة كان يمنع إدخالها في وقتها. القفل عند
        # الاستلام (التكلفة الواقعة تُثبَّت فيه) أو عند الإلغاء/الإقفال.
        if shipment.status in (Shipment.Status.CANCELLED, Shipment.Status.CLOSED):
            raise serializers.ValidationError("شحنة ملغاة أو مقفولة: لا تُعدّل بنود تكلفتها.")
        return attrs


class ShipmentSerializer(DisplayNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    direction_display = serializers.CharField(source="get_direction_display", read_only=True)
    allocation_method_display = serializers.CharField(source="get_allocation_method_display", read_only=True)
    goods_value = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    costs_total = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    customs_duty = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    landed_total = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    total_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    lines_count = serializers.SerializerMethodField()
    # FT-9 إعلان صريح (لا تنفيذ ناقص صامت): لا حساب «بضاعة في
    # الطريق» ولا مقدمات مورد في هذا الموديول — الاعتراف المحاسبي
    # كله عند الاستلام، والسداد قبل الاستلام أو فوق الذمة مرفوض
    # في الخدمة. تنفيذ GIT/المقدمات مؤجل لأنه يحتاج حسابات ربط
    # ومسار إقفال عند الاستلام وعكسًا، لا حقلًا شكليًا.
    goods_in_transit_recognized = serializers.SerializerMethodField()
    supplier_advance_supported = serializers.SerializerMethodField()
    accounting_recognition_ar = serializers.SerializerMethodField()

    def get_goods_in_transit_recognized(self, obj):
        return False

    def get_supplier_advance_supported(self, obj):
        return False

    def get_accounting_recognition_ar(self, obj):
        if obj.received_at is not None:
            return "مستلمة: البضاعة وذمة المورد مثبتتان بقيد الاستلام."
        return (
            "غير مستلمة: لا بضاعة في الطريق ولا ذمة مورد في الدفاتر بعد — "
            "الاعتراف عند الاستلام فقط، ولا سداد/مقدمة للمورد قبل الاستلام (مرفوض صراحة)."
        )

    class Meta:
        model = Shipment
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "number",
            "direction",
            "direction_display",
            "supplier",
            "supplier_name",
            "customer",
            "customer_name",
            "reference",
            "origin_country",
            "arrival_port",
            "bill_of_lading_no",
            "shipping_date",
            "arrival_date",
            "currency",
            "currency_code",
            "exchange_rate",
            "allocation_method",
            "allocation_method_display",
            "warehouse",
            "warehouse_name",
            "status",
            "status_display",
            "notes",
            "goods_value",
            "costs_total",
            "customs_duty",
            "landed_total",
            "total_quantity",
            "lines_count",
            "goods_in_transit_recognized",
            "supplier_advance_supported",
            "accounting_recognition_ar",
            "received_at",
            "delivered_at",
            "delivery_journal_entry",
            "journal_entry",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "number",
            "status",
            "received_at",
            "delivered_at",
            "delivery_journal_entry",
            "journal_entry",
            "created_at",
            "updated_at",
        ]
        # company تُملأ من الطلب (perform_create) لا من الواجهة: كانت مطلوبة
        # في السيريالايزر فترفض الشاشة كل إنشاء بـ400 «الشركة: هذا الحقل مطلوب»
        # رغم أن العرض يمرّرها — أول خطوة في نشاط الاستيراد كانت مستحيلة.
        read_only_fields = [
            "company",
            "number",
            "status",
            "received_at",
            "journal_entry",
            "created_at",
            "updated_at",
        ]

    def get_lines_count(self, obj):
        return obj.lines.count()

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        company = _company(self, attrs)
        supplier = attrs.get("supplier", getattr(self.instance, "supplier", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        rate = attrs.get("exchange_rate", getattr(self.instance, "exchange_rate", None))
        if company is not None:
            if supplier is not None and supplier.company_id != company.pk:
                raise serializers.ValidationError({"supplier": "المورّد يجب أن يتبع نفس الشركة."})
            if branch is not None and branch.company_id != company.pk:
                raise serializers.ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
            if warehouse is not None and warehouse.company_id != company.pk:
                raise serializers.ValidationError({"warehouse": "المخزن يجب أن يتبع نفس الشركة."})
        if rate is not None and rate <= 0:
            raise serializers.ValidationError({"exchange_rate": "سعر الصرف يجب أن يكون أكبر من صفر."})
        # عملة أجنبية بلا سعر صرف صريح = تقييم ١:١ بصمت: بضاعة بـ١٠٠ دولار
        # تُسجّل ١٠٠ جنيهًا ويدخل المخزون والذمم بسُدس قيمتها. الفاتورة
        # (create_invoice_from_shipment) ترفض الافتراض نفسه؛ الشحنة كانت
        # تقبله، فيختلف تقييم المستند عن تقييم بيعه.
        currency = attrs.get("currency", getattr(self.instance, "currency", None))
        company_currency_id = getattr(company, "currency_id", None) if company is not None else None
        if (
            (self.instance is None or "currency" in attrs)
            and currency is not None
            and company_currency_id is not None
            and currency.pk != company_currency_id
        ):
            if "exchange_rate" not in attrs:
                raise serializers.ValidationError(
                    {"exchange_rate": f"الشحنة بعملة {currency.code} وسعر الصرف غير محدد — أدخل سعر الصرف صراحةً."}
                )
        shipping = attrs.get("shipping_date", getattr(self.instance, "shipping_date", None))
        arrival = attrs.get("arrival_date", getattr(self.instance, "arrival_date", None))
        if shipping and arrival and arrival < shipping:
            raise serializers.ValidationError({"arrival_date": "تاريخ الوصول لا يسبق تاريخ الشحن."})
        if self.instance is not None:
            if self.instance.received_at is not None:
                # المخزن داخل القفل: البيع من الشحنة يصرف من مخزن الشحنة،
                # فتغييره بعد الاستلام يجعل الفاتورة تصرف من مخزن لم يستلم
                # البضاعة (أو من مخزون بلا مخزن) — ورصيد المخزن يخالف المستند.
                # وطريقة التوزيع داخل القفل: تغييرها ثم إعادة التوزيع تعيد
                # كتابة تكلفة الوحدة الواقعة بعد ترحيلها إلى المخزون.
                locked = {
                    "supplier",
                    "branch",
                    "currency",
                    "exchange_rate",
                    "direction",
                    "warehouse",
                    "allocation_method",
                }
                if locked & set(attrs):
                    raise serializers.ValidationError("شحنة مستلمة: لا تعديل في بيانات الشراء بعد الاستلام.")
            if self.instance.status == Shipment.Status.CANCELLED and attrs:
                raise serializers.ValidationError("شحنة ملغاة لا تُعدّل.")
        return attrs


class LetterOfCreditSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    shipment_number = serializers.CharField(source="shipment.display_number", read_only=True)
    currency_code = serializers.CharField(source="currency.code", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    amount = _non_negative(max_digits=16, decimal_places=2)
    margin_balance = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)

    class Meta:
        model = LetterOfCredit
        fields = [
            "id",
            "company",
            "branch",
            "number",
            "bank_name",
            "supplier",
            "supplier_name",
            "shipment",
            "shipment_number",
            "currency",
            "currency_code",
            "amount",
            "open_date",
            "expiry_date",
            "status",
            "status_display",
            "treasury_account",
            "margin_amount",
            "margin_used",
            "margin_balance",
            "opened_at",
            "settled_at",
            "closed_at",
            "open_entry",
            "close_entry",
            "notes",
            "created_at",
            "updated_at",
        ]
        # نفس سبب الشحنة: الشركة تأتي من الطلب في perform_create، وطلبها من
        # الواجهة كان يرفض إنشاء الاعتماد المستندي بـ400 «الشركة مطلوبة».
        # وهامش الاعتماد يُدار من مسارات open/settle/close لا من الحفظ المباشر.
        read_only_fields = [
            "company",
            "treasury_account",
            "margin_amount",
            "margin_used",
            "opened_at",
            "settled_at",
            "closed_at",
            "open_entry",
            "close_entry",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        company = _company(self, attrs)
        number = (attrs.get("number", getattr(self.instance, "number", "")) or "").strip()
        if not number:
            raise serializers.ValidationError({"number": "رقم الاعتماد مطلوب."})
        supplier = attrs.get("supplier", getattr(self.instance, "supplier", None))
        shipment = attrs.get("shipment", getattr(self.instance, "shipment", None))
        if company is not None:
            if supplier is not None and supplier.company_id != company.pk:
                raise serializers.ValidationError({"supplier": "المورّد يجب أن يتبع نفس الشركة."})
            if shipment is not None and shipment.company_id != company.pk:
                raise serializers.ValidationError({"shipment": "الشحنة يجب أن تتبع نفس الشركة."})
        # الاعتماد المستندي مستند فرع، والشحنة مستند فرع: ربط اعتماد فرع
        # بشحنة فرع آخر يجعل شحنة فرع تظهر داخل اعتماد فرع لا يخصه (وقائمة
        # الاعتمادات مصفّاة بالفرع، فالمستخدم لا يرى الشحنة ولا مصدرها).
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if shipment is not None and branch is not None and shipment.branch_id not in (None, branch.pk):
            raise serializers.ValidationError({"shipment": "الشحنة من فرع آخر — اعتماد الفرع يخص شحنات فرعه."})
        opened = attrs.get("open_date", getattr(self.instance, "open_date", None))
        expiry = attrs.get("expiry_date", getattr(self.instance, "expiry_date", None))
        if opened and expiry and expiry < opened:
            raise serializers.ValidationError({"expiry_date": "تاريخ الانتهاء يسبق تاريخ الفتح."})
        # اعتماد ملغي لا يعود مفتوحًا بنقرة: الإلغاء قرار مُسجَّل، والرجوع
        # عنه بلا مستند جديد يمحو أثره من المتابعة البنكية. الاعتماد الجديد
        # برقم جديد هو الطريق.
        if (
            self.instance is not None
            and self.instance.status == LetterOfCredit.Status.CANCELLED
            and attrs.get("status", LetterOfCredit.Status.CANCELLED) != LetterOfCredit.Status.CANCELLED
        ):
            raise serializers.ValidationError({"status": "اعتماد ملغي لا يُعاد فتحه — أنشئ اعتمادًا جديدًا."})
        return attrs


class CustomsDeclarationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    shipment_number = serializers.CharField(source="shipment.display_number", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    duty_difference = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    declared_value = _non_negative(max_digits=16, decimal_places=2)
    duty_amount = _non_negative(max_digits=16, decimal_places=2)
    vat_amount = _non_negative(max_digits=16, decimal_places=2)
    paid_duty = _non_negative(max_digits=16, decimal_places=2)
    paid_vat = _non_negative(max_digits=16, decimal_places=2)

    class Meta:
        model = CustomsDeclaration
        fields = [
            "id",
            "shipment",
            "shipment_number",
            "declaration_no",
            "customs_office",
            "declaration_date",
            "declared_value",
            "duty_amount",
            "vat_amount",
            "paid_duty",
            "paid_vat",
            "treasury_account",
            "duty_difference",
            "status",
            "status_display",
            "journal_entry",
            "posted_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["status", "journal_entry", "posted_at", "created_at", "updated_at"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        shipment = attrs.get("shipment", getattr(self.instance, "shipment", None))
        if shipment is None:
            raise serializers.ValidationError({"shipment": "اختر الشحنة."})
        _assert_shipment_branch(self, shipment)
        if shipment.received_at is not None:
            raise serializers.ValidationError("البيان الجمركي يُنشأ ويُعتمد قبل استلام الشحنة.")
        if self.instance is not None and self.instance.status == CustomsDeclaration.Status.POSTED:
            raise serializers.ValidationError("بيان مرحّل لا يُعدّل — اعكس القيد أولًا.")
        return attrs


class ShipmentSaleLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="shipment_line.product.name", read_only=True)

    class Meta:
        model = ShipmentSaleLine
        fields = ["id", "shipment_line", "product_name", "quantity", "landed_unit_cost", "cost_total"]
        read_only_fields = fields


class ShipmentSaleSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.display_number", read_only=True)
    invoice_total = serializers.DecimalField(source="invoice.total", max_digits=16, decimal_places=2, read_only=True)
    invoice_status = serializers.CharField(source="invoice.status", read_only=True)
    # عملة الفاتورة وسعر صرفها: بند FT-10 — قائمة بيع الشحنة كانت تعرض
    # الإجمالي بلا عملة، فيُقرأ ٢٨٬٠٠٠ دولار كأنه جنيه. العملة الفارغة =
    # عملة الشركة.
    invoice_currency = serializers.SerializerMethodField()
    invoice_exchange_rate = serializers.SerializerMethodField()
    invoice_total_fc = serializers.DecimalField(
        source="invoice.total_fc", max_digits=16, decimal_places=2, read_only=True
    )
    lines = ShipmentSaleLineSerializer(many=True, read_only=True)

    class Meta:
        model = ShipmentSale
        fields = [
            "id",
            "shipment",
            "invoice",
            "invoice_number",
            "invoice_total",
            "invoice_status",
            "invoice_currency",
            "invoice_exchange_rate",
            "invoice_total_fc",
            "lines",
            "created_at",
        ]
        read_only_fields = fields

    def get_invoice_currency(self, obj):
        currency = getattr(obj.invoice, "currency", None)
        if currency is not None:
            return currency.code
        company = getattr(obj.invoice, "company", None)
        return company.currency.code if company is not None else None

    def get_invoice_exchange_rate(self, obj):
        rate = getattr(obj.invoice, "exchange_rate", None)
        return str(rate) if rate is not None else None


class AccruedCostSettlementSerializer(DisplayNumberMixin, serializers.ModelSerializer):
    """سداد مستحقات التكاليف (2120) — قراءة فقط بعد الإنشاء (المستند مرحَّل بقيده)."""

    shipment_number = serializers.CharField(source="shipment.display_number", read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    declaration_no = serializers.CharField(source="customs_declaration.declaration_no", read_only=True)

    class Meta:
        model = AccruedCostSettlement
        fields = [
            "id",
            "company",
            "branch",
            "number",
            "settlement_date",
            "amount",
            "treasury_account",
            "treasury_name",
            "shipment",
            "shipment_number",
            "customs_declaration",
            "declaration_no",
            "supplier",
            "supplier_name",
            "cost_kind",
            "notes",
            "journal_entry",
            "created_at",
        ]
        read_only_fields = fields
