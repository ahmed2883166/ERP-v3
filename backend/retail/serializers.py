from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import F, Sum
from rest_framework import serializers

from core.models import Branch
from core.numbering import manual_number_error, manual_number_problem, number_in_use
from core.serializers import (
    BlankableDateField,
    CompanyScopedRelatedFieldsMixin,
    DocumentNumberField,
    NonNegativeLineMixin,
)

from core.permissions import default_branch_for_create
from core.validation import MAX_LINE_TAX_RATE, line_tax_rate_error
from partners.models import Customer
from permissions.services import user_has_permission_in_request
from price_lists.services import document_discount, effective_price_list
from treasury.models import TreasuryAccount
from warehouses.models import StorageLocation, Warehouse

from .accounts import PRODUCT_ACCOUNT_FIELDS, PRODUCT_ACCOUNT_KINDS, PRODUCT_ACCOUNT_LABELS
from .payment_guards import payment_method_account_error
from .models import (
    Category,
    CustomerAdvance,
    CustomerAdvanceAllocation,
    CustomerAdvanceRecognition,
    CustomerAdvanceRefund,
    CustomerAdvanceScheduleLine,
    CustomerReceipt,
    DeliveryNote,
    DeliveryNoteLine,
    InventoryValuationAssessment,
    InvoiceLineSerial,
    OpeningStock,
    PosSession,
    Product,
    ProductBatch,
    ProductExchange,
    ProductExchangeLine,
    ProductSerial,
    ProductUnit,
    UnitOfMeasure,
    ReceiptAllocation,
    SalesInvoice,
    SalesmanCommission,
    SalesmanCommissionSettlement,
    SalesInvoiceAdjustment,
    SalesInvoiceAdjustmentItem,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesPayment,
    SalesQuotation,
    SalesQuotationLine,
    SalesReturn,
    SalesReturnLine,
    Stock,
    StockAdjustment,
    StockAdjustmentLine,
    StockCostLayer,
    StockCountLine,
    StockCountSession,
    StockMovement,
    StockTransfer,
    StockTransferLine,
    StockTransferReceipt,
)
from .services import apply_sales_invoice_adjustments, compute_invoice_totals, sales_invoice_payment_for
from .uom import resolve_line_unit
from core.clock import today as clock_today


def _line_pricing(company, customer, price_list, product, on_date, quantity=None, currency=None):
    """حلّ سطر من قائمة الأسعار: السعر + خصم البند + خصم شريحة الكمية."""
    from price_lists.services import resolve_line_pricing

    return resolve_line_pricing(
        company=company,
        kind="SALE",
        product=product,
        price_list=price_list,
        partner=customer,
        on_date=on_date,
        quantity=quantity if quantity is not None else Decimal("1"),
        currency=currency,
    )


def _price_from_list(company, customer, price_list, product, on_date, quantity=None):
    """سعر بند من قائمة الأسعار (صريحة → قوائم العميل → الافتراضية)،
    وإلا سعر بيع المنتج — السعر الصريح في البند يلغيها دائمًا.

    quantity: كمية البند — بها تُطبَّق شريحة الكمية الصحيحة، لا شريحة 1
    (فاتورة/أمر بكمية 10 كان يأخذ سعر شريحة الوحدة)."""
    price = _line_pricing(company, customer, price_list, product, on_date, quantity=quantity).unit_price
    return price if price is not None else product.sale_price


def _applied_price_list(pricings, effective_list, document_discount_applied):
    """القائمة التي سعّرت المستند فعلًا — لتُحفظ على المستند كأثر (قوائم الأسعار #2).

    الحلّ يمرّ بالقوائم بالترتيب (صريحة → قوائم الشريك → الافتراضية) وقد
    يسعّر بندًا من قائمة وبند آخر من التي بعدها. وجود قائمة «سارية» لا
    يعني أنها سعّرت شيئًا، فلا تُحفظ قائمة لم تلمس سعرًا ولا خصمًا: تُحفظ
    القائمة الوحيدة التي وردت في حلّ البنود، أو قائمة المستند عند تعدّدها،
    أو قائمة الخصم على الإجمالي حين لم يسعّر أي بند منها.
    """
    used = {}
    for pricing in pricings:
        if pricing.price_list is not None:
            used[pricing.price_list.pk] = pricing.price_list
    if len(used) == 1:
        return next(iter(used.values()))
    if len(used) > 1:
        if effective_list is not None and effective_list.pk in used:
            return effective_list
        return next(iter(used.values()))
    return effective_list if document_discount_applied else None


class DocumentNumberMixin:
    """رقم المستند في الواجهة: الرقم الفعلي، وللمسودة «مسودة #<المعرّف>».

    الرقم لا يُمنح إلا عند الترحيل (core.numbering)، فلا يظهر حقل فارغ
    في أي شاشة أو مستند مطبوع قبل الترحيل.
    """

    def get_number(self, obj) -> str:
        from core.numbering import display_number

        return display_number(obj)


def validate_product_account_kinds(attrs, instance, company):
    """يرفض حسابًا من شركة أخرى أو من نوع غير مناسب لحسابات المنتج.

    الشركة: حماية صريحة ثانية بعد تضييق الاستعلام في الميكسن — مسار
    خدمي أو كائن متداخل قد لا يمر بالتضييق.
    النوع: حساب مصروف كحساب مخزون يُخرج المخزون من الأصول بصمت.
    """
    for field, kind in PRODUCT_ACCOUNT_KINDS.items():
        if field not in attrs:
            continue
        account = attrs.get(field)
        if account is None:
            continue
        if company is not None and account.company_id != company.pk:
            raise serializers.ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})
        if account.kind != kind:
            expected = {"asset": "أصل", "expense": "مصروف", "revenue": "إيراد"}[kind]
            raise serializers.ValidationError(
                {
                    field: (
                        f"{PRODUCT_ACCOUNT_LABELS[field]} يجب أن يكون حساب {expected} — "
                        f"الحساب «{account.code} {account.name_ar}» من نوع آخر."
                    )
                }
            )
    return attrs


class CategorySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    missing_accounts = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = [
            "id",
            "company",
            "name",
            "parent",
            "description",
            "inventory_account",
            "cogs_account",
            "revenue_account",
            "missing_accounts",
        ]
        read_only_fields = ["company"]

    def get_missing_accounts(self, obj) -> list[str]:
        """أسماء الحسابات غير المضبوطة على الفئة (ترجع للافتراضي بالكود)."""
        return [
            PRODUCT_ACCOUNT_LABELS[field]
            for field in PRODUCT_ACCOUNT_FIELDS
            if getattr(obj, f"{field}_id", None) is None
        ]

    def validate(self, attrs):
        company = attrs.get("company") or (self.instance.company if self.instance else None)
        if company is None:
            company = self.context.get("company")
        return validate_product_account_kinds(attrs, self.instance, company)


class UnitOfMeasureSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """وحدة قياس للشركة — شاشة «وحدات القياس»."""

    class Meta:
        model = UnitOfMeasure
        fields = ["id", "company", "name", "is_active", "created_at"]
        read_only_fields = ["company", "created_at"]

    def validate_name(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("اسم الوحدة مطلوب.")
        if len(value) > 64:
            raise serializers.ValidationError("اسم الوحدة أطول من المسموح (64 حرفًا).")
        company = self._company()
        if company is not None:
            duplicates = UnitOfMeasure.objects.filter(company=company, name=value)
            if self.instance is not None:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            if duplicates.exists():
                raise serializers.ValidationError("يوجد وحدة بنفس الاسم في هذه الشركة.")
        return value

    def validate(self, attrs):
        # الشركة تأتي من الطلب (CompanyScopedMixin.perform_create) لا من
        # الـbody؛ ولو مرّرت صريحةً فلا بد أن تطابق شركة الطلب.
        request_company = self._company()
        if request_company is None:
            raise serializers.ValidationError({"company": "لا توجد شركة نشطة."})
        sent = attrs.get("company")
        if sent is not None and sent.pk != request_company.pk:
            raise serializers.ValidationError({"company": "الوحدة تُعرَّف داخل شركة الطلب فقط."})
        attrs["company"] = request_company
        return attrs


class ProductUnitSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """وحدة بديلة للصنف بمعامل تحويل إلى وحدته الأساسية."""

    unit_name = serializers.CharField(source="unit.name", read_only=True)

    class Meta:
        model = ProductUnit
        fields = [
            "id",
            "product",
            "unit",
            "unit_name",
            "factor",
            "purchase_price",
            "sale_price",
            "barcode",
            "is_active",
        ]

    def validate_factor(self, value):
        if value is None or Decimal(str(value)) <= 0:
            raise serializers.ValidationError("المعامل يجب أن يكون أكبر من صفر.")
        return value

    def validate(self, attrs):
        product = attrs.get("product", getattr(self.instance, "product", None))
        unit = attrs.get("unit", getattr(self.instance, "unit", None))
        if product is None or unit is None:
            raise serializers.ValidationError("الصنف والوحدة مطلوبان.")
        if unit.company_id != product.company_id:
            raise serializers.ValidationError({"unit": "الوحدة يجب أن تتبع نفس شركة الصنف."})
        if product.base_unit_id and product.base_unit_id == unit.pk:
            raise serializers.ValidationError({"unit": "هذه هي الوحدة الأساسية للصنف — عرّف عليها الوحدات البديلة فقط."})
        duplicates = ProductUnit.objects.filter(product=product, unit=unit)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError({"unit": "هذه الوحدة معرَّفة على الصنف بالفعل."})
        barcode = attrs.get("barcode")
        if barcode:
            clash = ProductUnit.objects.filter(product__company_id=product.company_id, barcode=barcode)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError({"barcode": "باركود الوحدة مستخدم لوحدة أخرى في نفس الشركة."})
        return attrs


class ProductSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    base_unit_name = serializers.CharField(source="base_unit.name", read_only=True)
    # الصورة نفسها تُرفع/تُقرأ من نقطة مخصصة تتحقق من بايتاتها
    # (GET/POST /retail/products/{id}/image/) — هنا علامة وجودها فقط
    # حتى لا تطلب الواجهة صورة غير موجودة لكل سطر.
    has_image = serializers.SerializerMethodField()

    def get_has_image(self, obj):
        return bool(obj.image)

    class Meta:
        model = Product
        fields = [
            "id",
            "company",
            "category",
            "category_name",
            "name",
            "sku",
            "barcode",
            "unit",
            "base_unit",
            "base_unit_name",
            "purchase_price",
            "sale_price",
            "tax_rate",
            "tax_code",
            # نوع سلع الجدول (0/1/2) لشيت إقرار القيمة المضافة.
            "schedule_goods_type",
            "cost_method",
            "standard_cost",
            "reorder_level",
            "has_image",
            "is_service",
            "is_active",
            "tracking_mode",
            "inventory_account",
            "cogs_account",
            "revenue_account",
        ]
        read_only_fields = ["company"]

    def to_internal_value(self, data):
        data = dict(data) if hasattr(data, "keys") else data
        # باركود فارغ = بلا باركود: يُحوَّل إلى None، وإلا صار "" قيمة
        # ثانية يكسرها قيد التفرّد داخل الشركة فيرد 500 بدل حفظ الصنف
        # (بند محتمل من مراجعة 15 ديسمبر).
        if "barcode" in data and isinstance(data.get("barcode"), str) and not data["barcode"].strip():
            data["barcode"] = None
        # اختيار كود ضريبي يملأ نسبة الصنف من الكود إن لم تُرسل نسبة صريحة.
        if data.get("tax_code"):
            from tax.models import TaxCode
            from tax.services import assert_tax_rate_matches_code

            try:
                code = TaxCode.objects.get(pk=data["tax_code"])
            except (TaxCode.DoesNotExist, ValueError, TypeError):
                pass  # يرفضه تحقق حقل tax_code نفسه برسالة واضحة.
            else:
                # نسبة صريحة تخالف نسبة الكود = تصنيف مغلوط (كود «معفاة»
                # بنسبة 14% كان يُرحّل ضريبة تحت تصنيف معفاة). النسبة
                # تُؤخذ من الكود أو يُحذف الكود.
                try:
                    assert_tax_rate_matches_code(code, data.get("tax_rate"))
                except ValueError as exc:
                    raise serializers.ValidationError({"tax_rate": str(exc)}) from None
                if "tax_rate" not in data:
                    data["tax_rate"] = str(code.rate)
        return super().to_internal_value(data)

    def validate(self, attrs):
        code = attrs.get("tax_code")
        company = attrs.get("company") or (self.instance.company if self.instance else None)
        if code is not None and company is not None and code.company_id != company.pk:
            raise serializers.ValidationError({"tax_code": "الكود الضريبي لا يخص هذه الشركة."})
        if company is None:
            company = self.context.get("company")
        validate_product_account_kinds(attrs, self.instance, company)
        barcode = attrs.get("barcode")
        if barcode:
            company = attrs.get("company") or (self.instance.company if self.instance else None)
            if company is None:
                request = self.context.get("request")
                company = getattr(getattr(request, "user", None), "company", None)
            if company is not None:
                duplicates = Product.objects.filter(company=company, barcode=barcode)
                if self.instance is not None:
                    duplicates = duplicates.exclude(pk=self.instance.pk)
                if duplicates.exists():
                    raise serializers.ValidationError({"barcode": "الباركود مستخدم لصنف آخر في نفس الشركة."})
        if self.instance is not None:
            self._guard_stock_settings(attrs)
        return attrs

    def _guard_stock_settings(self, attrs):
        """طريقة التكلفة/التتبع/كونه خدمة لا تتغير بعد وجود مخزون (A7).

        دفتر المخزون (الطبقات/المتوسط) بُني بطريقة معينة وقيمته هي
        رصيد 1200. تغيير الطريقة بعده يجعل الحركات التالية تُقيَّم
        بقاعدة أخرى على نفس الرصيد فينفصل الدفتر عن 1200 بلا قيد،
        وتحويل منتج إلى «خدمة» يُخرجه من التقييم ورصيده باقٍ في الدفتر،
        وإدخال تتبع تشغيلة/سيريال على مخزون قائم يتركه بلا تشغيلة.
        التغيير مسموح على منتج بلا مخزون ولا طبقات.

        التكلفة المعيارية نفسها تكلفةٌ دفترية: قيمة المخزون القائم
        تُقرأ منها، فتعديلها (أو تعديل سعر الشراء وهو بديلها عند صفرها)
        على صنف تقييمه معياري يعيد تقييم الرصيد بلا قيد مقابل في 1200
        — بند ٢/٦.
        """
        product = self.instance
        has_stock = (
            Stock.objects.filter(product=product).exclude(quantity=0).exists()
            or StockCostLayer.objects.filter(product=product, quantity__gt=0).exists()
        )
        if not has_stock:
            return
        if "cost_method" in attrs and attrs["cost_method"] != product.cost_method:
            raise serializers.ValidationError(
                {
                    "cost_method": (
                        "لا يمكن تغيير طريقة تقييم صنف له مخزون قائم — دفتر المخزون بُني بالطريقة "
                        "الحالية وقيمته هي رصيد 1200. صفّر مخزون الصنف أولًا أو أنشئ صنفًا جديدًا."
                    )
                }
            )
        if "is_service" in attrs and attrs["is_service"] and not product.is_service:
            raise serializers.ValidationError(
                {"is_service": "لا يمكن تحويل صنف له مخزون إلى منتج خدمة — رصيده وطبقاته باقية في دفتر المخزون."}
            )
        if "tracking_mode" in attrs and attrs["tracking_mode"] != product.tracking_mode:
            raise serializers.ValidationError(
                {
                    "tracking_mode": (
                        "لا يمكن تغيير وضع تتبع صنف له مخزون قائم — المخزون الحالي بلا تشغيلة/سيريال، "
                        "فتبقى حركاته غير متتبعة."
                    )
                }
            )
        self._guard_standard_cost(attrs)

    def _guard_standard_cost(self, attrs):
        """التكلفة المعيارية وسعر الشراء بديلها: لا يتغيران على صنف قائم.

        القيمة الدفترية للرصيد تُحسب من التكلفة المعيارية (أو من سعر
        الشراء إن كانت المعيارية صفرًا)، فتعديلها بلا قيد يجعل دفتر
        المخزون غير مطابق لـ1200: منتج معياري بتكلفة 100 ومخزون 10
        قيمته 1,000، وبعد تغييرها إلى 10 تصير قيمته 100 ورصيد 1200 باقٍ
        1,000 (بند ٢/٦). التقييم بطريقة أخرى (FIFO/AVG) لا يقرأ هذين
        الحقلين، فلا يُحظر التعديل فيهما.
        """
        from .costing import resolve_cost_method

        product = self.instance
        company = product.company
        if resolve_cost_method(company, product) != "STD":
            return
        if "cost_method" in attrs and attrs["cost_method"] != product.cost_method:
            # تغيير الطريقة نفسه محجوز فوق؛ لا فحص معياري إضافي.
            return
        standard_changed = "standard_cost" in attrs and attrs["standard_cost"] != product.standard_cost
        # سعر الشراء هو التكلفة الفعلية عندما تكون المعيارية صفرًا.
        price_is_cost = not product.standard_cost or product.standard_cost <= 0
        purchase_changed = (
            price_is_cost and "purchase_price" in attrs and attrs["purchase_price"] != product.purchase_price
        )
        if not (standard_changed or purchase_changed):
            return
        field = "standard_cost" if standard_changed else "purchase_price"
        raise serializers.ValidationError(
            {
                field: (
                    "لا يمكن تغيير التكلفة المعيارية لصنف له مخزون قائم — قيمة المخزون في 1200 "
                    "محسوبة بالتكلفة الحالية، فتغييرها يعيد تقييم الرصيد بلا قيد. "
                    "صفّر مخزون الصنف أو أنشئ صنفًا جديدًا بالتكلفة الجديدة."
                )
            }
        )

    def validate_tax_rate(self, value):
        # نسبة الصنف هي الافتراضي الذي يورثه كل بند فاتورة، فسالبها أو
        # نسبتها المستحيلة تُرفض هنا لا في القيد.
        error = line_tax_rate_error(value)
        if error:
            raise serializers.ValidationError(error)
        return value


class StockSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    # مخزون في الطريق: رصيد مخزن عابر (تحويل مشحون لم يُستلم بعد) —
    # ظاهر في تقارير المخزون لكنه غير متاح للبيع.
    warehouse_is_transit = serializers.BooleanField(source="warehouse.is_transit", read_only=True, default=False)
    in_transit = serializers.SerializerMethodField()
    branch_quantity = serializers.SerializerMethodField()
    low_stock = serializers.SerializerMethodField()
    # متوسط التكلفة المعروض: حقل AVG إن وُجد، وإلا المتوسط المرجح
    # لطبقات التكلفة المتبقية (FIFO/الافتتاحي) — لا يظهر 0.0000
    # وبالمخزون قيمة فعلية.
    average_cost = serializers.SerializerMethodField()

    class Meta:
        model = Stock
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "warehouse",
            "warehouse_name",
            "warehouse_is_transit",
            "in_transit",
            "product",
            "product_name",
            "quantity",
            "branch_quantity",
            "low_stock",
            "average_cost",
        ]
        read_only_fields = ["company", "branch", "warehouse", "product", "quantity", "average_cost"]

    def get_in_transit(self, obj):
        return bool(obj.warehouse_id and obj.warehouse.is_transit)

    def _branch_quantity(self, obj):
        annotated = getattr(obj, "branch_quantity", None)
        if annotated is not None:
            return annotated
        return Stock.objects.filter(
            company_id=obj.company_id, branch_id=obj.branch_id, product_id=obj.product_id
        ).aggregate(total=Sum("quantity"))["total"] or Decimal("0")

    def get_branch_quantity(self, obj):
        return str(self._branch_quantity(obj))

    def get_low_stock(self, obj):
        reorder_level = obj.product.reorder_level
        return bool(reorder_level > 0 and self._branch_quantity(obj) <= reorder_level)

    def _can_view_cost(self, obj):
        """صلاحية عرض التكلفة (retail:view_cost).

        بلا صلاحية يُعاد الحقل `null` لا صفرًا: صفر يعني «تكلفة صفر» وهو
        رقم كاذب، وnull يعني «غير مصرح بالعرض».
        """
        request = self.context.get("request")
        # بلا طلب (استخدام برمجي/تصدير داخلي) أو بطلب غير DRF (لوحة الإدارة):
        # لا فرع نشط ولا مستخدم طلب — تبقى القيمة كما هي.
        if request is None or not hasattr(request, "query_params"):
            return True
        company = getattr(getattr(request, "user", None), "company", None)
        return user_has_permission_in_request(request, company, "retail", "view_cost")

    def get_average_cost(self, obj):
        if not self._can_view_cost(obj):
            return None
        if obj.average_cost_initialized:
            return str(obj.average_cost or Decimal("0.0000"))
        if obj.average_cost and obj.average_cost > 0:
            return str(obj.average_cost)
        if hasattr(obj, "layer_cost_qty"):
            qty, value = obj.layer_cost_qty, obj.layer_cost_value
        else:
            layers = StockCostLayer.objects.filter(
                company_id=obj.company_id,
                branch_id=obj.branch_id,
                product_id=obj.product_id,
                warehouse_id=obj.warehouse_id,
                quantity__gt=0,
            ).aggregate(qty=Sum("quantity"), value=Sum(F("quantity") * F("unit_cost")))
            qty, value = layers["qty"], layers["value"]
        if qty and qty > 0:
            avg = (value or Decimal("0")) / qty
            return str(avg.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
        return str(obj.average_cost or Decimal("0.0000"))


class OpeningStockSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    class Meta:
        model = OpeningStock
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "warehouse",
            "warehouse_name",
            "product",
            "product_name",
            "quantity",
            "unit_cost",
            "value",
            "opening_date",
            "batch_number",
            "expiry_date",
            "serial_numbers",
            "status",
            "journal_entry",
            "reversal_journal_entry",
            "notes",
            "reversal_reason",
            "created_at",
            "reversed_at",
        ]
        read_only_fields = [
            "company",
            "value",
            "status",
            "journal_entry",
            "reversal_journal_entry",
            "reversal_reason",
            "created_at",
            "reversed_at",
        ]
        extra_kwargs = {"branch": {"required": False}}

    def validate(self, attrs):
        # الفرع يُملأ من فرع المستخدم عند الإنشاء، وفرع آخر مرفوض.
        return default_branch_for_create(self, attrs)


class StockCostLayerSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    class Meta:
        model = StockCostLayer
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "warehouse",
            "warehouse_name",
            "product",
            "product_name",
            "quantity",
            "unit_cost",
            "source_type",
            "source_id",
            "created_at",
        ]
        read_only_fields = ["company"]


class StockMovementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    location_name = serializers.CharField(source="location.name", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "warehouse",
            "warehouse_name",
            "location",
            "location_name",
            "product",
            "product_name",
            "kind",
            "quantity",
            "unit_cost",
            "total_cost",
            "source_type",
            "source_id",
            "created_at",
        ]
        read_only_fields = ["company"]


def _max_line_discount_pct(company) -> Decimal:
    """حد خصم بند البيع من إعدادات الشركة (افتراضي 10%).

    إعداد لكل شركة في AccountingSettings.max_line_discount_pct بدل رقم
    محفور في الكود؛ غياب صف الإعدادات = الافتراضي.
    """
    from accounting.models import AccountingSettings

    if company is None:
        return Decimal("10")
    value = AccountingSettings.objects.filter(company=company).values_list("max_line_discount_pct", flat=True).first()
    return Decimal(str(value)) if value is not None else Decimal("10")


class SalesInvoiceLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    tax_code_name = serializers.CharField(source="tax_code.name", read_only=True)
    # الوحدة التي أُدخل بها البند؛ معاملها يُحسب في الخادم من وحدات
    # الصنف (لا يُقبل من الواجهة) ويُحفظ على السطر لقطةً وقت الإدخال.
    unit_name = serializers.CharField(source="unit.name", read_only=True)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.0001"))
    # السعر اختياري: يُحلّ من قائمة الأسعار (شريحة الكمية) إن لم ترسله الواجهة.
    unit_price = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False)
    # alias للواجهة: تقبل "price" كبديل لـ unit_price
    price = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), write_only=True, required=False
    )
    # أرقام السيريال المباعة في البند (لمنتج متتبع بالسيريال) — تُقرأ
    # من سطور InvoiceLineSerial، وتُكتب عند إنشاء الفاتورة.
    serial_numbers = serializers.ListField(
        child=serializers.CharField(max_length=128),
        required=False,
        allow_empty=True,
    )

    class Meta:
        model = SalesInvoiceLine
        fields = [
            "id",
            "product",
            "product_name",
            "quantity",
            "unit",
            "unit_name",
            "unit_factor",
            "unit_price",
            "price",
            "description",
            "tax_rate",
            "tax_code",
            "tax_code_name",
            "discount_amount",
            "line_total",
            "unit_cost",
            "cogs_amount",
            "delivered_quantity",
            "delivered_cogs",
            "batch",
            "serial_numbers",
        ]
        read_only_fields = [
            "line_total",
            "unit_cost",
            "cogs_amount",
            "delivered_quantity",
            "delivered_cogs",
            "unit_factor",
        ]
        extra_kwargs = {"unit_price": {"required": False}}

    def to_internal_value(self, data):
        data = dict(data) if hasattr(data, "keys") else data
        if "price" in data and "unit_price" not in data:
            data["unit_price"] = data.pop("price")
        # اختيار كود ضريبي يملأ النسبة المخزنة على البند إن لم تُرسل
        # نسبة صريحة — النسبة الصريحة دائمًا تتغلب، والمخزنة بعدها
        # مصدر الحقيقة للتقارير والإقرار.
        if data.get("tax_code"):
            from tax.models import TaxCode
            from tax.services import assert_tax_rate_matches_code

            try:
                code = TaxCode.objects.get(pk=data["tax_code"])
            except (TaxCode.DoesNotExist, ValueError, TypeError):
                pass  # يرفضه تحقق حقل tax_code نفسه برسالة واضحة.
            else:
                # نسبة صريحة تخالف نسبة الكود = تصنيف مغلوط (كود «معفاة»
                # بنسبة 14% كان يُرحّل ضريبة تحت تصنيف معفاة).
                try:
                    assert_tax_rate_matches_code(code, data.get("tax_rate"))
                except ValueError as exc:
                    raise serializers.ValidationError({"tax_rate": str(exc)}) from None
                if "tax_rate" not in data:
                    data["tax_rate"] = str(code.rate)
        return super().to_internal_value(data)

    def validate(self, attrs):
        """أرقام البند تُفحص قبل الحفظ: سالب أو نسبة مستحيلة = 400 برسالة عربية.

        نسبة الضريبة الافتراضية تأتي من الصنف إن لم تُرسل صراحةً، فتُفحص
        القيمة الفعّالة لا المرسلة فقط. وخصم البند لا يتجاوز قيمته: تجاوزه
        كان يجعل صافي البند سالبًا فيمر إجمالي سالب إلى القيد.
        """
        product = attrs.get("product", getattr(self.instance, "product", None))
        # وحدة السطر: تُحل على وحدات الصنف نفسها (أساسية أو بديلة)،
        # ومعاملها يُحسب هنا ويُحفظ على السطر — لا يُقبل رقم من الواجهة.
        if "unit" in attrs or self.instance is None:
            try:
                unit_obj, factor = resolve_line_unit(product, attrs.get("unit"))
            except ValueError as exc:
                raise serializers.ValidationError({"unit": str(exc)}) from exc
            attrs["unit"] = unit_obj
        # صنف موقوف لا يُباع (بند محتمل من مراجعة 15 ديسمبر): الإيقاف يعني
        # «لا مزيد من التعامل»، وبند فاتورة عليه يخرجه للمخزون والذمة رغمه.
        # (المرتجع لا يُمنع: صنف أُوقف بعد بيعه يبقى قابلًا للرد.)
        if product is not None and not product.is_active:
            raise serializers.ValidationError({"product": f"الصنف {product.name} موقوف — لا يُضاف إلى فاتورة بيع."})
        tax_rate = attrs.get("tax_rate")
        if tax_rate is None and product is not None:
            tax_rate = product.tax_rate
        error = line_tax_rate_error(tax_rate)
        if error:
            raise serializers.ValidationError({"tax_rate": error})
        discount = attrs.get("discount_amount")
        if discount is not None:
            discount = Decimal(str(discount))
            if discount < 0:
                raise serializers.ValidationError({"discount_amount": "خصم البند لا يكون سالبًا."})
            quantity = attrs.get("quantity", getattr(self.instance, "quantity", None))
            unit_price = attrs.get("unit_price", getattr(self.instance, "unit_price", None))
            if quantity is not None and unit_price is not None:
                gross = Decimal(str(quantity)) * Decimal(str(unit_price))
                if discount > gross:
                    raise serializers.ValidationError(
                        {"discount_amount": "خصم البند أكبر من قيمته — قلّل الخصم أو ارفع سعر الوحدة."}
                    )
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # السيريالات محمّلة مسبقًا في القائمة (lines__serials__serial):
        # استعلام واحد لكل السطور بدل استعلام لكل سطر.
        if "serials" in getattr(instance, "_prefetched_objects_cache", {}):
            rows = instance.serials.all()
        else:
            rows = instance.serials.select_related("serial").all()
        data["serial_numbers"] = [row.serial.serial_number for row in rows]
        remaining = self.context.get("_returnable_line_quantities", {}).get(instance.pk)
        if remaining is not None:
            data["remaining_return_quantity"] = format(remaining, ".3f")
        return data


class SalesPaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)

    class Meta:
        model = SalesPayment
        fields = [
            "id",
            "invoice",
            "treasury_account",
            "treasury_account_name",
            "method",
            "amount",
        ]
        read_only_fields = ["invoice"]

    def validate(self, attrs):
        """الدفعة المختلطة: طريقة معروفة وحساب من نوعها.

        بلا هذا الحارس كانت دفعة «نقدي» على حساب بنكي (أو طريقة غير
        معروفة) تصل للخدمة: تُتجاهل صامتة عند مطابقة الدرج أو ترفع 500
        عند الترحيل — والمحصّل النقدي للوردية يظهر غلطًا في الحالتين.
        """
        from treasury.models import TreasuryAccount

        method = attrs.get("method", getattr(self.instance, "method", None))
        account = attrs.get("treasury_account", getattr(self.instance, "treasury_account", None))
        if method is not None and method not in SalesPayment.Method.values:
            raise serializers.ValidationError({"method": "طريقة الدفع غير معروفة — نقدي أو تحويل بنكي."})
        if method is not None and account is not None:
            kind = getattr(account, "kind", None)
            if kind is None and getattr(account, "pk", None):
                kind = TreasuryAccount.objects.filter(pk=account.pk).values_list("kind", flat=True).first()
            if method == SalesPayment.Method.CASH and kind != TreasuryAccount.Kind.CASH:
                raise serializers.ValidationError(
                    {"treasury_account": "الدفعة النقدية تحتاج حساب خزينة نقديًا (صندوق)، لا حسابًا بنكيًا."}
                )
            if method == SalesPayment.Method.BANK and kind == TreasuryAccount.Kind.CASH:
                raise serializers.ValidationError(
                    {"treasury_account": "التحويل البنكي يحتاج حساب خزينة بنكيًا، لا صندوقًا نقديًا."}
                )
        return attrs


class SalesInvoiceAdjustmentItemSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    calc_type_display = serializers.CharField(source="get_calc_type_display", read_only=True)
    return_policy_display = serializers.CharField(source="get_return_policy_display", read_only=True)

    class Meta:
        model = SalesInvoiceAdjustmentItem
        fields = [
            "id",
            "company",
            "customer",
            "customer_name",
            "name",
            "kind",
            "kind_display",
            "calc_type",
            "calc_type_display",
            "value",
            "account",
            "account_name",
            "tax_rate",
            "return_policy",
            "return_policy_display",
            "apply_by_default",
            "is_active",
            "sort_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def validate(self, attrs):
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        account = attrs.get("account", getattr(self.instance, "account", None))
        if customer is not None and account is not None and customer.company_id != account.company_id:
            raise serializers.ValidationError({"account": "الحساب تابع لشركة أخرى."})
        if account is not None and not account.is_active:
            raise serializers.ValidationError({"account": "الحساب غير نشط — اختر حسابًا نشطًا."})
        for field in ("value", "tax_rate"):
            value = attrs.get(field, getattr(self.instance, field, 0))
            if value is not None and value < 0:
                raise serializers.ValidationError({field: "القيمة لا يمكن أن تكون سالبة."})
        return attrs


class SalesInvoiceAdjustmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    return_policy_display = serializers.CharField(source="get_return_policy_display", read_only=True)

    class Meta:
        model = SalesInvoiceAdjustment
        fields = [
            "id",
            "invoice",
            "item",
            "name",
            "kind",
            "kind_display",
            "amount",
            "calc_type",
            "value",
            "account",
            "account_name",
            "tax_rate",
            "return_policy",
            "return_policy_display",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "invoice",
            "item",
            "name",
            "kind",
            "calc_type",
            "value",
            "account",
            "tax_rate",
            "return_policy",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        if self.instance is not None and self.instance.invoice.status not in (
            SalesInvoice.Status.DRAFT,
            SalesInvoice.Status.REJECTED,
        ):
            raise serializers.ValidationError("لا يمكن تعديل بند فاتورة غير مسودة.")
        amount = attrs.get("amount", getattr(self.instance, "amount", None))
        if amount is not None and amount < 0:
            raise serializers.ValidationError({"amount": "مبلغ البند لا يكون سالبًا."})
        return attrs


class SalesInvoiceListSerializer(serializers.ListSerializer):
    """يبني خريطة السداد مرة واحدة لكل عملاء الصفحة بدل مرة لكل عميل.

    `payment_status` و`paid_amount` و`remaining_amount` و`excess_amount`
    تقرأ `sales_invoice_payment_for` التي تبني خريطة كاملة لكل عميل
    (~٦ استعلامات لكل واحد)؛ صفحة من ١٠٠ فاتورة لعشرات العملاء كانت
    تكلّف مئات الاستعلامات. هنا تُحمَّل الخريطة مرة واحدة لعملاء الصفحة
    وتُمرَّر عبر السياق، والحساب نفسه لا يتغيّر.
    """

    def to_representation(self, data):
        items = list(data.all() if hasattr(data, "all") else data)
        if items:
            from retail.services import _payment_map_prefetch

            self._context["_sales_payment_prefetch"] = _payment_map_prefetch(
                items[0].company, {inv.customer_id for inv in items}
            )
            request = self.context.get("request")
            if getattr(request, "query_params", {}).get("include_returnable") == "1":
                from retail.services import remaining_sales_return_line_quantities

                self._context["_returnable_line_quantities"] = remaining_sales_return_line_quantities(items)
        return super().to_representation(items)


class LineDiscountTotalMixin(serializers.Serializer):
    """إجمالي البنود وخصمها بعملة المستند، بلا ضريبة أو تسويات المستند."""

    gross_line_subtotal = serializers.SerializerMethodField(
        help_text="إجمالي البنود قبل كل الخصومات، بعملة المستند، بدون الضريبة أو الإضافات."
    )
    line_discount_total = serializers.SerializerMethodField(
        help_text="إجمالي خصومات البنود بعملة المستند، لا يشمل خصم المستند."
    )

    def get_gross_line_subtotal(self, obj):
        total = sum(
            (
                (line.quantity * line.unit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                for line in obj.lines.all()
            ),
            Decimal("0"),
        )
        return format(total, ".2f")

    def get_line_discount_total(self, obj):
        total = sum((line.discount_amount for line in obj.lines.all()), Decimal("0"))
        return format(total, ".2f")


def _manual_price_gap(pricing, unit_price, quantity, unit=None, base_unit=None, fallback_price=None):
    """فرق السعر اليدوي عن سعر قائمة الأسعار لسطر واحد، بعملة المستند.

    تعديل السعر لأسفل خصمٌ فعلي (LM-001) لكنه لا يظهر في أي حقل خصم لأن
    السعر نفسه هو المخفَّض، فكان يمرّ خارج سياسة الخصم وتقاريرها في
    الفواتير العادية (نقطة البيع وحدها كانت تسجّله). هنا يُحسب الفرق
    ليُسجَّل في `manual_price_discount` ويدخل فحص حد الاعتماد.
    """
    # وحدة بديلة: سعرها ليس سعر قائمة الأساس، فلا تُقارَن به (لا فرق وهمي).
    unit_id = getattr(unit, "pk", None)
    base_id = getattr(base_unit, "pk", None)
    if unit_id is not None and base_id is not None and unit_id != base_id:
        return Decimal("0")
    # سعر القائمة: من قائمة الأسعار إن وُجدت، وإلا سعر بيع الصنف — نفس
    # السعر الذي يُحلّ به البند حين لا يرسل المستخدم سعرًا.
    list_price = getattr(pricing, "unit_price", None)
    if list_price is None:
        list_price = fallback_price
    if list_price is None:
        return Decimal("0")
    list_price = Decimal(str(list_price))
    typed = Decimal(str(unit_price or 0))
    if list_price <= typed:
        return Decimal("0")
    return ((list_price - typed) * Decimal(str(quantity or 0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class SalesInvoiceSerializer(
    LineDiscountTotalMixin, DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    # خانة الرقم: تُقرأ معروضةً وتُكتب يدويًا (رقم يكتبه المستخدم بنفسه،
    # بصلاحية الترحيل، ويُفحص تكراره عند الترحيل).
    number = DocumentNumberField()
    lines = SalesInvoiceLineSerializer(many=True)
    payments = SalesPaymentSerializer(many=True, required=False)
    adjustments = serializers.ListField(child=serializers.DictField(), required=False, write_only=True)
    adjustments_detail = serializers.SerializerMethodField()
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    salesman_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    # حالة السداد — محسوبة للعرض فقط (دفعات مباشرة + تخصيص إيصالات
    # العميل FIFO)؛ انظر retail/services.py::sales_invoice_payment_map.
    payment_status = serializers.SerializerMethodField()
    paid_amount = serializers.SerializerMethodField()
    # مخصوم بمقاصة مطالبة (سداد غير نقدي) — منفصل عن المدفوع نقدًا.
    discount_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()
    excess_amount = serializers.SerializerMethodField()
    # المرتجع المرحّل على الفاتورة — سطر صريح في التفاصيل.
    returned_amount = serializers.SerializerMethodField()
    # شيك مستلَم لم يُصفَّ بعد: الحالة تبقى «مدفوعة» (الذمة انتقلت للشيك)،
    # وهذان الحقلان يعرضان على الشاشة أن النقد لم يدخل بعد.
    pending_cheque_amount = serializers.SerializerMethodField()
    pending_cheques = serializers.SerializerMethodField()
    # حالة الفاتورة الإلكترونية (اختيارية) — فارغة إن لا سجل ربط.
    einvoice_status = serializers.SerializerMethodField()
    # مرجع مستند العكس (رقمه وتاريخه) — يُقرأ من annotation في القائمة، فلا
    # استعلام لكل صف. غائب خارج مسار القائمة/التفصيل ⇒ null بلا كسر.
    reversal_entry_number = serializers.SerializerMethodField()
    reversal_entry_date = serializers.SerializerMethodField()
    # سبب تخفيض سعر بند عن قائمة الأسعار — إلزامي حين يوجد فرق، وكتابة فقط
    # (يُسجَّل في تدقيق المستند، لا يُخزَّن في الفاتورة).
    manual_price_discount_reason = serializers.CharField(
        required=False, allow_blank=True, write_only=True, max_length=255
    )
    # مرجع مستند العكس (رقمه وتاريخه) — يُقرأ من annotation في القائمة، فلا
    # استعلام لكل صف. غائب خارج مسار القائمة/التفصيل ⇒ null بلا كسر.
    reversal_entry_number = serializers.SerializerMethodField()
    reversal_entry_date = serializers.SerializerMethodField()

    class Meta:
        model = SalesInvoice
        list_serializer_class = SalesInvoiceListSerializer
        # الفاتورة بلا تاريخ: يُؤخذ تاريخ اليوم بدل رفض المستند كله.
        # وبلا فرع: يُملأ من الفرع النشط للطلب (هيدر X-Branch) كما في بقية
        # المستندات — كان required على مستوى الحقل فيرفض 400 قبل أن يصل
        # إلى default_branch_for_create الذي يملؤه.
        extra_kwargs = {"invoice_date": {"required": False}, "branch": {"required": False}}
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "sales_order",
            "number",
            "invoice_date",
            "due_date",
            "payment_method",
            "treasury_account",
            "warehouse",
            "status",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "discount_total",
            "price_list_discount",
            "price_list_discount_fc",
            "manual_price_discount",
            "tax_total",
            "total",
            "currency",
            "exchange_rate",
            "subtotal_fc",
            "discount_total_fc",
            "tax_total_fc",
            "total_fc",
            "cost_center",
            "wht_rate",
            "wht_amount",
            "wht_amount_fc",
            "journal_entry",
            "notes",
            "terms",
            "po_reference",
            "salesman",
            "salesman_name",
            "commission_rate",
            "commission_amount",
            "lines",
            "payments",
            "adjustments",
            "adjustments_detail",
            "created_at",
            "rejection_reason",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "created_by",
            "created_by_name",
            "payment_status",
            "paid_amount",
            "discount_amount",
            "remaining_amount",
            "excess_amount",
            "reversal_entry_number",
            "reversal_entry_date",
            "returned_amount",
            "pending_cheque_amount",
            "pending_cheques",
            "einvoice_status",
            # سبب تخفيض السعر اليدوي: كتابة فقط (يُسجَّل في تدقيق المستند،
            # ولا يُخزَّن في الفاتورة) — لازم يكون في fields وإلا DRF يرفضه.
            "manual_price_discount_reason",
            "reversal_entry_number",
            "reversal_entry_date",
            "price_list",
        ]
        read_only_fields = [
            "company",
            "status",
            "price_list_discount",
            "price_list_discount_fc",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "tax_total",
            "total",
            "subtotal_fc",
            "tax_total_fc",
            "total_fc",
            "wht_amount",
            "wht_amount_fc",
            "commission_amount",
            "journal_entry",
            "created_at",
            "rejection_reason",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "created_by",
            "created_by_name",
            "payment_status",
            "paid_amount",
            "discount_amount",
            "remaining_amount",
            "excess_amount",
            "returned_amount",
            "pending_cheque_amount",
            "pending_cheques",
        ]

    def get_adjustments_detail(self, obj):
        return SalesInvoiceAdjustmentSerializer(obj.adjustments.all(), many=True).data

    def _payment(self, obj):
        return sales_invoice_payment_for(self.context, obj)

    def get_payment_status(self, obj):
        return self._payment(obj)["payment_status"]

    def get_paid_amount(self, obj):
        return str(self._payment(obj)["paid_amount"])

    def get_discount_amount(self, obj):
        return str(self._payment(obj).get("discount_amount", Decimal("0")))

    def get_remaining_amount(self, obj):
        return str(self._payment(obj)["remaining_amount"])

    def get_excess_amount(self, obj):
        return str(self._payment(obj).get("excess_amount", Decimal("0")))

    def get_pending_cheque_amount(self, obj):
        return str(self._payment(obj).get("pending_cheque_amount", Decimal("0")))

    def get_pending_cheques(self, obj):
        return self._payment(obj).get("pending_cheques", [])

    def get_returned_amount(self, obj):
        return str(self._payment(obj).get("returned_amount", Decimal("0")))

    def get_reversal_entry_number(self, obj):
        return getattr(obj, "reversal_entry_number", None) or None

    def get_reversal_entry_date(self, obj):
        value = getattr(obj, "reversal_entry_date", None)
        return value.isoformat() if value else None

    def get_einvoice_status(self, obj):
        record = getattr(obj, "einvoice_record", None)
        return record.status if record is not None else None

    def get_salesman_name(self, obj):
        if obj.salesman_id is None:
            return None
        name = (obj.salesman.get_full_name() or "").strip()
        return name or obj.salesman.username

    def get_approved_by_name(self, obj):
        if obj.approved_by_id is None:
            return None
        name = (obj.approved_by.get_full_name() or "").strip()
        return name or obj.approved_by.username

    def get_created_by_name(self, obj):
        if obj.created_by_id is None:
            return None
        name = (obj.created_by.get_full_name() or "").strip()
        return name or obj.created_by.username

    def _validate_payment_method_account(self, attrs):
        """`CASH` على خزينة نقدية، و`BANK` على حساب بنكي — وإلا رفض بالاسمين."""
        from treasury.models import TreasuryAccount

        method = attrs.get("payment_method", getattr(self.instance, "payment_method", None))
        account = attrs.get("treasury_account", getattr(self.instance, "treasury_account", None))
        if method is None:
            return
        if method not in SalesInvoice.PaymentMethod.values:
            raise serializers.ValidationError({"payment_method": f"طريقة الدفع «{method}» غير معروفة."})
        if method in (SalesInvoice.PaymentMethod.CREDIT, SalesInvoice.PaymentMethod.MIXED):
            # الآجل بلا حساب، والمختلط يتحقق منه حارس الدفعات المفصّل.
            return
        # نقدي/بنكي بلا حساب خزينة: رفض عند الحفظ برسالة تسمّي المطلوب، بدل
        # اختيار صامت لحساب أول في الشاشة ثم فشل عند الترحيل.
        if account is None:
            raise serializers.ValidationError(
                {
                    "treasury_account": (
                        "الفاتورة النقدية/البنكية تحتاج حساب خزينة صريحًا — اختر الصندوق أو البنك الذي دخلت عليه النقود."
                    )
                }
            )
        kind = getattr(account, "kind", None)
        if kind is None and getattr(account, "pk", None):
            kind = TreasuryAccount.objects.filter(pk=account.pk).values_list("kind", flat=True).first()
        name = getattr(account, "name", None) or str(account)
        if method == SalesInvoice.PaymentMethod.CASH and kind != TreasuryAccount.Kind.CASH:
            raise serializers.ValidationError(
                {
                    "treasury_account": f"فاتورة نقدية على حساب «{name}» وهو ليس خزينة نقدية — اختر الصندوق أو غيّر الطريقة."
                }
            )
        if method == SalesInvoice.PaymentMethod.BANK and kind == TreasuryAccount.Kind.CASH:
            raise serializers.ValidationError(
                {
                    "treasury_account": f"فاتورة بنكية على حساب «{name}» وهو درج نقدي — اختر الحساب البنكي أو غيّر الطريقة."
                }
            )

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        company = attrs.get("company")
        if company is None and self.instance is not None:
            company = self.instance.company
        if company is None:
            from core.permissions import company_from_request

            company = company_from_request(self.context["request"])
        if company is None:
            company = self.context["request"].user.company
        if "number" in attrs:
            self._validate_manual_number(attrs, company)
        invoice_date = attrs.get("invoice_date")
        if invoice_date is None and self.instance is not None:
            invoice_date = self.instance.invoice_date
        if invoice_date is None:
            invoice_date = clock_today()
        # طريقة الدفع تتبع نوع حساب الخزينة: فاتورة BANK على درج نقدي كانت
        # تُقبل (الحساب هو درج الوردية)، فتُسجَّل الدفعة بنكًا بينما النقد
        # يدخل الدرج فعلًا، وإغلاق الوردية يحسب النقد وحده ⇒ عجز وهمي.
        # الحارس هنا على مستوى الفاتورة، وحارس الدفعة المختلطة يبقى تحته.
        # (أُعيد بعد ما شاله كوميت الساعة 84f524d/#474 بالخطأ.)
        self._validate_payment_method_account(attrs)
        # عميل موقوف لا يُباع له (بند محتمل من مراجعة 15 ديسمبر).
        customer_obj = attrs.get("customer", getattr(self.instance, "customer", None))
        if customer_obj is not None and not customer_obj.is_active:
            raise serializers.ValidationError({"customer": f"العميل {customer_obj.name} موقوف — لا تُصدر له فاتورة."})
        salesman = attrs.get("salesman", getattr(self.instance, "salesman", None))
        if salesman is not None and salesman.company_id != company.pk:
            raise serializers.ValidationError({"salesman": "البائع لا ينتمي إلى هذه الشركة."})
        # نسبة العمولة: صريحة على الفاتورة تتقدّم، وإلا الافتراضية المضبوطة
        # للمندوب في شركته. بلا مندوب تبقى صفرًا فلا عمولة.
        if salesman is None:
            attrs["commission_rate"] = Decimal("0")
        elif "commission_rate" not in attrs:
            from .models import SalesmanCommission

            default_rate = (
                SalesmanCommission.objects.filter(company=company, salesman=salesman, is_active=True)
                .values_list("rate", flat=True)
                .first()
            )
            if default_rate is not None:
                attrs["commission_rate"] = default_rate
        rate = attrs.get("commission_rate")
        if rate is not None and (rate < 0 or rate > 100):
            raise serializers.ValidationError({"commission_rate": "نسبة العمولة بين 0 و100."})
        order = attrs.get("sales_order", getattr(self.instance, "sales_order", None))
        if order is not None:
            if order.company_id != company.pk:
                raise serializers.ValidationError({"sales_order": "أمر البيع لا ينتمي إلى هذه الشركة."})
            customer = attrs.get("customer", getattr(self.instance, "customer", None))
            if customer is not None and order.customer_id != customer.pk:
                raise serializers.ValidationError({"sales_order": "أمر البيع لعميل آخر غير عميل الفاتورة."})
            branch = attrs.get("branch", getattr(self.instance, "branch", None))
            if branch is not None and order.branch_id != branch.pk:
                raise serializers.ValidationError({"sales_order": "أمر البيع لفرع آخر غير فرع الفاتورة."})
            # أمر المسودة لا يُربط بفاتورة: تحويله لفاتورة يُثبّت بيعًا لم
            # يوافق عليه أحد (نفس قرار convert_order_to_invoice في دفعة 5).
            if order.status == SalesOrder.Status.DRAFT:
                raise serializers.ValidationError({"sales_order": "أمر البيع مسودة — أكّده أولًا قبل ربطه بفاتورة."})
            if order.status == SalesOrder.Status.CANCELLED:
                raise serializers.ValidationError({"sales_order": "أمر البيع ملغي — لا يمكن ربط فاتورة به."})
        for line in attrs.get("lines", []):
            product = line.get("product")
            if product is not None and product.company_id != company.pk:
                raise serializers.ValidationError("بند من شركة أخرى.")
            tax_code = line.get("tax_code")
            if tax_code is not None:
                if tax_code.company_id != company.pk:
                    raise serializers.ValidationError("الكود الضريبي لا ينتمي إلى هذه الشركة.")
                error = tax_code.effectiveness_error(invoice_date)
                if error:
                    raise serializers.ValidationError(error)
        # خصم المنبع للفاتورة الآجلة فقط: في النقدي/البنك/المختلط
        # يُحصَّل الإجمالي كاملًا فلا أثر محاسبيًا للخصم المحسوب
        # والمخزَّن — يُرفض صراحة بدل تخزينه بلا قيد.
        payment_method = attrs.get(
            "payment_method", getattr(self.instance, "payment_method", SalesInvoice.PaymentMethod.CREDIT)
        )
        wht_rate = attrs.get("wht_rate", getattr(self.instance, "wht_rate", Decimal("0")))
        # سقف النسبة: خصم منبع 250% يقلب الصافي سالبًا (بند ٣٦ — البوليصة
        # تُبقي النسبة قابلة للضبط قبل الترحيل، لكن داخل المدى المعقول).
        if wht_rate is not None and (Decimal(str(wht_rate or "0")) < 0 or Decimal(str(wht_rate or "0")) > 100):
            raise serializers.ValidationError({"wht_rate": "نسبة خصم المنبع بين 0 و 100."})
        # نفس حارس الموديل، لكن بمفتاح الحقل حتى تعرض الشاشة الخطأ على
        # حساب الخزينة نفسه بدل خطأ عام.
        account = attrs.get("treasury_account", getattr(self.instance, "treasury_account", None))
        if account is not None and payment_method in (
            SalesInvoice.PaymentMethod.CASH,
            SalesInvoice.PaymentMethod.BANK,
        ):
            from treasury.models import TreasuryAccount

            kind = getattr(account, "kind", None)
            if payment_method == SalesInvoice.PaymentMethod.CASH and kind != TreasuryAccount.Kind.CASH:
                raise serializers.ValidationError(
                    {"treasury_account": "الفاتورة النقدية تحتاج حساب خزينة نقديًا (صندوق)، لا حسابًا بنكيًا."}
                )
            if payment_method == SalesInvoice.PaymentMethod.BANK and kind == TreasuryAccount.Kind.CASH:
                raise serializers.ValidationError(
                    {"treasury_account": "الفاتورة البنكية تحتاج حساب خزينة بنكيًا، لا صندوقًا نقديًا."}
                )
        if payment_method != SalesInvoice.PaymentMethod.CREDIT and Decimal(str(wht_rate or "0")) > 0:
            raise serializers.ValidationError(
                {"wht_rate": "خصم المنبع للفاتورة الآجلة فقط — لا يُحسب في فاتورة نقدي/بنك/مختلط."}
            )
        for entry in attrs.get("adjustments", []):
            if not entry.get("item"):
                raise serializers.ValidationError({"adjustments": "اختر بند الإضافة/الخصم."})
            if entry.get("amount") is not None:
                if isinstance(entry["amount"], bool):
                    raise serializers.ValidationError({"adjustments": "مبلغ البند غير صالح — أدخل رقمًا."})
                try:
                    amount = Decimal(str(entry["amount"]))
                except (InvalidOperation, ValueError, TypeError):
                    raise serializers.ValidationError({"adjustments": "مبلغ البند غير صالح — أدخل رقمًا."})
                if not amount.is_finite():
                    raise serializers.ValidationError({"adjustments": "مبلغ البند غير صالح — أدخل رقمًا."})
                if amount < 0:
                    raise serializers.ValidationError({"adjustments": "مبلغ البند لا يكون سالبًا."})
        return attrs

    def _validate_manual_number(self, attrs, company):
        """رقم الفاتورة اليدوي: بصلاحية الترحيل، وعلى مسودة، وبلا تكرار.

        الكتابة اليدوية ليست صلاحية جديدة: من يملك ترحيل فواتير البيع يكتب
        الرقم، وغيره تُرفض كتابته برسالة صريحة. الفحص هنا مبكر (تجربة أفضل)،
        والحكم النهائي في claim_manual_number عند الترحيل.
        """
        manual = (attrs.get("number") or "").strip()
        attrs["number"] = manual
        if not manual:
            return
        request = self.context.get("request")
        if not user_has_permission_in_request(request, company, "retail", "post"):
            raise serializers.ValidationError({"number": "كتابة رقم الفاتورة يدويًا تحتاج صلاحية ترحيل فواتير البيع."})
        if self.instance is not None and self.instance.status not in (
            SalesInvoice.Status.DRAFT,
            SalesInvoice.Status.REJECTED,
        ):
            raise serializers.ValidationError(
                {"number": "رقم فاتورة صادرة من الترحيل لا يُعدَّل — اعكس الفاتورة وأصدر غيرها."}
            )
        problem = manual_number_problem("INV", manual, "فاتورة البيع")
        if problem is not None:
            raise serializers.ValidationError({"number": problem})
        if number_in_use(SalesInvoice, company.pk, manual, exclude_pk=getattr(self.instance, "pk", None)):
            raise serializers.ValidationError({"number": manual_number_error("فاتورة البيع", manual)})

    def _assert_price_change_allowed(self, lines_data, *, company, customer, price_list, invoice_date):
        """تعديل سعر البند في فاتورة البيع يحتاج retail:approve على الخادم.

        الواجهة ترسل السعر مع كل بند، فما يُفحص هو الفرق: بند بسعر يخالف
        سعر قائمة الأسعار (أو سعر بيع المنتج) لا يمر إلا لحامل صلاحية
        الاعتماد. الخصم ليس تعديل سعر — له حقله discount_amount وخصم
        الفاتورة، ويبقى بصلاحياته القائمة.
        """
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return
        differs = False
        reason = ""
        for line in lines_data:
            sent = line.get("unit_price")
            if sent is not None:
                catalog = _price_from_list(
                    company, customer, price_list, line["product"], invoice_date, quantity=line.get("quantity")
                )
                if Decimal(str(sent)) != Decimal(str(catalog or 0)):
                    differs = True
                    reason = "تعديل سعر البند في فاتورة البيع يحتاج صلاحية الاعتماد (retail:approve)."
                    break
            # نسبة ضريبة البند: تغييرها يغيّر الضريبة المستحقة للدولة، فهو
            # تعديل مالي كالسعر لا يمرّ لحامل صلاحية الإنشاء وحدها.
            sent_rate = line.get("tax_rate")
            product = line.get("product")
            if sent_rate is not None and product is not None:
                if Decimal(str(sent_rate)) != Decimal(str(product.tax_rate or 0)):
                    differs = True
                    reason = "تعديل نسبة ضريبة البند يحتاج صلاحية الاعتماد (retail:approve)."
                    break
            # خصم البند الكبير تعديل سعر فعلي: فاتورة 114 صارت 10 بخصم 104
            # بلا أي اعتماد. الخصم الصغير (حتى 10% من قيمة البند) يبقى على
            # حقله بلا اعتماد كما هو القرار القائم، وما فوقه يحتاج retail:approve.
            sent_discount = line.get("discount_amount")
            if sent_discount is not None:
                discount_value = Decimal(str(sent_discount or 0))
                if discount_value < 0:
                    raise serializers.ValidationError({"lines": "خصم البند لا يكون سالبًا."})
                pricing = _line_pricing(
                    company,
                    customer,
                    price_list,
                    line["product"],
                    invoice_date,
                    quantity=line.get("quantity"),
                )
                sent_price = line.get("unit_price")
                price_for_check = (
                    Decimal(str(sent_price))
                    if sent_price is not None
                    else Decimal(
                        str(pricing.unit_price if pricing.unit_price is not None else line["product"].sale_price)
                    )
                )
                gross = Decimal(str(line.get("quantity") or 0)) * price_for_check
                limit_pct = _max_line_discount_pct(company)
                # خصم قائمة الأسعار سياسة معتمدة على القائمة نفسها — لا يدخل
                # في حد الخصم اليدوي؛ الزائد عليه وحده هو ما يحتاج اعتمادًا.
                list_discount = pricing.discounts_for(gross)[2]
                if gross > 0 and (discount_value - list_discount) > (gross * limit_pct / Decimal("100")):
                    differs = True
                    reason = (
                        f"خصم بند يتجاوز {limit_pct.normalize():f}% من قيمته يحتاج صلاحية الاعتماد (retail:approve) — "
                        "للخصم العام استخدم خصم الفاتورة."
                    )
                    break
        if not differs:
            return
        if not user_has_permission_in_request(request, company, "retail", "approve"):
            raise serializers.ValidationError({"lines": reason})

    def _assert_document_discount_allowed(
        self, discount_input, lines_data, *, company, customer, price_list, invoice_date
    ):
        """خصم الفاتورة الكبير يخضع لنفس بوابة خصم البند: نفس الحد ونفس الصلاحية.

        الخصم كان يُنقل من السطر إلى الترويسة فيمرّ بلا اعتماد (فاتورة 100
        بخصم مستند 90 تُحفظ بإجمالي 10)، ورسالة رفض خصم البند نفسها كانت
        تدلّ على هذا الباب. البوابة واحدة في المكانين.
        """
        if discount_input in (None, ""):
            return
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return
        try:
            discount_value = Decimal(str(discount_input or 0))
        except (TypeError, ValueError, ArithmeticError):
            return
        if discount_value <= 0:
            return
        gross = Decimal("0")
        for line in lines_data:
            price = line.get("unit_price")
            if price is None:
                price = (
                    _price_from_list(
                        company,
                        customer,
                        price_list,
                        line["product"],
                        invoice_date,
                        quantity=line.get("quantity"),
                    )
                    or 0
                )
            gross += Decimal(str(line.get("quantity") or 0)) * Decimal(str(price))
        # الخصم الكلي = خصم المستند + خصوم البنود: فحص كل واحد على حدة كان
        # يمرّر 1000 خصم بند + 1000 خصم مستند على فاتورة 10000 (20%) لأن كل
        # فحص يرى نصف الحقيقة.
        total_discount = discount_value
        for line in lines_data:
            try:
                total_discount += Decimal(str(line.get("discount_amount") or 0))
            except (TypeError, ValueError, ArithmeticError):
                continue
        # نصيب قائمة الأسعار من الخصم (خصومات البنود + خصم القائمة على
        # المستند) سياسة معتمدة على القائمة، لا يدخل حد الخصم اليدوي.
        list_baseline = Decimal("0")
        for line in lines_data:
            try:
                quantity = Decimal(str(line.get("quantity") or 0))
            except (TypeError, ValueError, ArithmeticError):
                continue
            line_price = line.get("unit_price")
            if line_price is None:
                line_price = _price_from_list(
                    company, customer, price_list, line["product"], invoice_date, quantity=line.get("quantity")
                )
            pricing = _line_pricing(
                company, customer, price_list, line["product"], invoice_date, quantity=line.get("quantity")
            )
            list_baseline += pricing.discounts_for(quantity * Decimal(str(line_price or 0)))[2]
        effective_list = effective_price_list(
            company=company, kind="SALE", partner=customer, on_date=invoice_date, explicit=price_list
        )
        list_baseline += document_discount(effective_list, gross)
        limit_pct = _max_line_discount_pct(company)
        if gross <= 0 or (total_discount - list_baseline) <= (gross * limit_pct / Decimal("100")):
            return
        if not user_has_permission_in_request(request, company, "retail", "approve"):
            raise serializers.ValidationError(
                {
                    "discount_total": (
                        f"خصم فاتورة يتجاوز {limit_pct.normalize():f}% من قيمتها يحتاج صلاحية الاعتماد "
                        "(retail:approve) — نفس حد خصم البند."
                    )
                }
            )

    def create(self, validated_data):
        lines_data = validated_data.pop("lines", [])
        payments_data = validated_data.pop("payments", [])
        adjustments_data = validated_data.pop("adjustments", None)
        if not lines_data:
            raise serializers.ValidationError("الفاتورة تحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("invoice_date", clock_today())
        self._assert_price_change_allowed(
            lines_data,
            company=validated_data["company"],
            customer=validated_data.get("customer"),
            price_list=validated_data.get("price_list"),
            invoice_date=validated_data["invoice_date"],
        )
        # تاريخ الاستحقاق من شرط سداد العميل إن لم يُرسل صراحةً.
        if not validated_data.get("due_date"):
            from partners.services import due_date_for

            validated_data["due_date"] = due_date_for(validated_data.get("customer"), validated_data["invoice_date"])
        # الخصم المُدخل بعملة الفاتورة: الحقل discount_total في الطلب
        # هو خصم بعملة الفاتورة — يُحفظ في discount_total_fc، ويُحسب
        # الأساسي (discount_total) في compute_invoice_totals.
        # خصم العميل التلقائي: يُطبَّق فقط إن لم يُرسل خصم في الطلب
        # (خصم صريح يلغي خصم العميل، ويمكن تعديله بعدها من الصفحة).
        auto_discount = "discount_total" not in validated_data
        discount_input = validated_data.pop("discount_total", None)
        # سبب فرق السعر اليدوي: حقل كتابة فقط، يُسحب قبل create/setattr.
        manual_reason_input = validated_data.pop("manual_price_discount_reason", "")
        self._assert_document_discount_allowed(
            discount_input,
            lines_data,
            company=validated_data["company"],
            customer=validated_data.get("customer"),
            price_list=validated_data.get("price_list"),
            invoice_date=validated_data["invoice_date"],
        )
        # عملة أجنبية بلا سعر صريح: سعر الصرف الفعّال في تاريخ الفاتورة،
        # وإن لم يوجد يُرفض الإنشاء (لا سعر خاطئ بصمت).
        currency = validated_data.get("currency")
        if currency is not None:
            from currency.services import resolve_rate_for_invoice

            try:
                _, rate = resolve_rate_for_invoice(
                    validated_data["company"],
                    currency,
                    validated_data.get("invoice_date", clock_today()),
                    validated_data.get("exchange_rate"),
                )
            except ValueError as exc:
                raise serializers.ValidationError(str(exc))
            validated_data["exchange_rate"] = rate
        else:
            validated_data["exchange_rate"] = Decimal("1")
        with transaction.atomic():
            company = validated_data["company"]
            # الرقم يُمنح عند الترحيل لا عند الإنشاء (core.numbering).
            invoice = SalesInvoice.objects.create(**validated_data)
            if discount_input is not None:
                invoice.discount_total_fc = Decimal(str(discount_input))
            price_list_discount_fc = Decimal("0")
            manual_price_gap_fc = Decimal("0")
            line_pricings = []
            for line_data in lines_data:
                product = line_data["product"]
                serial_numbers = line_data.pop("serial_numbers", None)
                # حلّ السطر من قائمة الأسعار: السعر والخصم (خصم البند +
                # شريحة الكمية) معًا — الخصم جزء من السعر وليس قرارًا
                # يدويًا من المستخدم.
                pricing = _line_pricing(
                    company,
                    invoice.customer,
                    invoice.price_list,
                    product,
                    invoice.invoice_date,
                    quantity=line_data["quantity"],
                    currency=invoice.currency,
                )
                if pricing.conflict:
                    raise serializers.ValidationError({"lines": pricing.conflict})
                if pricing.currency_mismatch:
                    raise serializers.ValidationError({"lines": pricing.currency_mismatch})
                line_pricings.append(pricing)
                resolved_price = (
                    line_data["unit_price"]
                    if line_data.get("unit_price") is not None
                    else (pricing.unit_price if pricing.unit_price is not None else product.sale_price)
                )
                # فرق السعر اليدوي عن القائمة: خصم فعلي لم يكن يُسجَّل هنا.
                manual_price_gap_fc += _manual_price_gap(
                    pricing,
                    resolved_price,
                    line_data["quantity"],
                    unit=line_data.get("unit"),
                    base_unit=getattr(product, "base_unit", None),
                    fallback_price=getattr(product, "sale_price", None),
                )
                # الخصم لا يتجاوز قيمة البند حتى حين لا ترسل الواجهة سعرًا
                # (يُحلّ من قائمة الأسعار): فحص سطر البند لا يرى السعر حينها،
                # فكان خصم 104 على بند 114 يمر ويُخرج فاتورة بـ10.
                gross = Decimal(str(line_data["quantity"])) * Decimal(str(resolved_price or 0))
                list_line_discount = pricing.discounts_for(gross)[2]
                sent_discount = line_data.get("discount_amount")
                line_discount = list_line_discount if sent_discount is None else Decimal(str(sent_discount))
                if line_discount < 0:
                    raise serializers.ValidationError({"lines": "خصم البند لا يكون سالبًا."})
                if line_discount > gross:
                    raise serializers.ValidationError(
                        {"lines": "خصم البند أكبر من قيمته — قلّل الخصم أو ارفع سعر الوحدة."}
                    )
                # نصيب قائمة الأسعار من خصم السطر: السياسة التي لا تحتاج اعتمادًا.
                price_list_discount_fc += min(line_discount, list_line_discount)
                line = SalesInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    unit=line_data.get("unit"),
                    quantity=line_data["quantity"],
                    unit_price=resolved_price,
                    description=line_data.get("description", ""),
                    tax_rate=line_data.get("tax_rate", product.tax_rate),
                    tax_code=line_data.get("tax_code"),
                    discount_amount=line_discount,
                    batch=line_data.get("batch"),
                )
                if serial_numbers:
                    from .tracking import validate_serials_for_sale

                    rows = validate_serials_for_sale(
                        company=company, branch=invoice.branch, product=product, serial_numbers=serial_numbers
                    )
                    for row in rows:
                        InvoiceLineSerial.objects.create(invoice_line=line, serial=row)
            for pay_data in payments_data:
                SalesPayment.objects.create(invoice=invoice, **pay_data)
            subtotal = sum((line.line_total for line in invoice.lines.all()), Decimal("0"))
            effective_list = effective_price_list(
                company=company,
                kind="SALE",
                partner=invoice.customer,
                on_date=invoice.invoice_date,
                explicit=invoice.price_list,
            )
            list_document_discount = document_discount(effective_list, subtotal)
            # القائمة التي سعّرت الفاتورة تُحفظ عليها: بلاها لا أثر يوضّح أي
            # قائمة طبّقت (فاتورة عميل له قائمة كانت تُحفظ بلا قائمة أبدًا،
            # فيضيع الأثر ويُعاد الحلّ من جديد عند كل تعديل).
            if invoice.price_list_id is None:
                applied_list = _applied_price_list(line_pricings, effective_list, list_document_discount > 0)
                if applied_list is not None:
                    invoice.price_list = applied_list
            if discount_input is not None:
                # خصم صريح من الشاشة: نصيبه من القائمة سياسة، والزائد عليها يدوي.
                price_list_discount_fc += min(Decimal(str(discount_input)), list_document_discount)
            elif list_document_discount > 0:
                # خصم القائمة على إجمالي المستند يحل محل خصم العميل التلقائي:
                # خصمان عامّان على نفس الفاتورة يُخصمان مرتين.
                invoice.discount_total_fc = list_document_discount
                price_list_discount_fc += list_document_discount
            elif auto_discount:
                from partners.services import customer_discount_amount

                invoice.discount_total_fc = customer_discount_amount(invoice.customer, subtotal)
            invoice.price_list_discount_fc = price_list_discount_fc
            invoice.manual_price_discount = manual_price_gap_fc
            if manual_price_gap_fc > 0:
                # سبب إلزامي لأي فرق سعر يدوي (نفس قاعدة نقطة البيع).
                from .services import validate_override_reason

                try:
                    self._manual_price_reason = validate_override_reason(
                        manual_reason_input, label="تخفيض سعر بند عن قائمة الأسعار"
                    )
                except ValueError as exc:
                    raise serializers.ValidationError({"manual_price_discount_reason": str(exc)})
            try:
                apply_sales_invoice_adjustments(invoice, adjustments_data)
            except ValueError as exc:
                raise serializers.ValidationError({"adjustments": str(exc)})
            try:
                compute_invoice_totals(invoice)
            except ValueError as exc:
                # خصم أو إجمالي غير منطقي: رفض 400 برسالة الخدمة نفسها
                # بدل انفجار 500 من داخل المعاملة.
                raise serializers.ValidationError(str(exc))
            invoice.save(
                update_fields=[
                    "subtotal",
                    "discount_total",
                    "tax_total",
                    "total",
                    "subtotal_fc",
                    "discount_total_fc",
                    "tax_total_fc",
                    "total_fc",
                    "wht_amount",
                    "wht_amount_fc",
                    "price_list_discount_fc",
                    "price_list_discount",
                    "manual_price_discount",
                    "price_list",
                ]
            )
        return invoice

    @staticmethod
    def _linked_documents(invoice):
        """المستندات التي بُنيت عليها الفاتورة (بوالص/أوامر خدمة/دورة اشتراك)."""
        labels = []
        if invoice.pk is not None:
            if invoice.waybills.exists():
                labels.append("بوالص نقل")
            if invoice.service_orders.exists():
                labels.append("أوامر خدمة")
            # دورة اشتراك خدمة: الفاتورة المسودة تُبنى من الدورة وحدها بلا
            # أوامر، فكانت تفلت من الحارس ويُعدَّل عميلها/بنودها بينما
            # الدورة ما زالت تقول مبلغها — إيراد وذمم لا تطابق العقد.
            if getattr(invoice, "service_billing_cycle", None) is not None:
                labels.append("دورات اشتراك خدمة")
        return labels

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = SalesInvoice.objects.select_for_update().get(pk=instance.pk)
        # التعديل مسموح في المسودة والمرفوضة فقط: الفاتورة بانتظار الاعتماد
        # مقفلة حتى يقرر المدير، والمعتمدة/المرحّلة/المعكوسة لا تُعدَّل.
        if instance.status not in (SalesInvoice.Status.DRAFT, SalesInvoice.Status.REJECTED):
            raise serializers.ValidationError("لا يمكن تعديل فاتورة بانتظار الاعتماد أو معتمدة أو مرحّلة أو معكوسة.")
        lines_data = validated_data.pop("lines", None)
        payments_data = validated_data.pop("payments", None)
        adjustments_data = validated_data.pop("adjustments", None)
        # فاتورة بُنيت على بوالص نقل أو أوامر خدمة: بنودها وأسعارها
        # لقطات من تلك المستندات، وعميلها هو عميل البوالص. تعديلها قبل
        # الترحيل يفصل الإيراد عن المستند الذي أنشأها (بوليصة تشير إلى
        # فاتورة لعميل آخر ببنود أخرى). الصحيح: إلغاء الفاتورة وإعادة
        # إنشائها من المستندات.
        linked = self._linked_documents(instance)
        if linked:
            # الشروط المالية للفاتورة المرتبطة لقطات من مستندها المصدر:
            # خصم يدوي أو فرع آخر أو سعر صرف أو خصم منبع على المسودة يفصل
            # الإيراد عن المستند (بوليصة 10,000/صاحب عربية 9,000 بخصم 9,000
            # تُرحَّل بربح دفتر −8,000 وعكس إيراد غير مفوتر كامل).
            frozen = {
                "customer",
                "lines",
                "currency",
                "invoice_date",
                "branch",
                "exchange_rate",
                "discount_total",
                # طريقة الدفع وحساب التحصيل شرط تعاقدي أيضًا: فاتورة خدمة
                # بُنيت من أمر/دورة آجلة كانت تُحوَّل نقديًا (فتُرحّل على
                # الصندوق بدل الذمة)، والخدمة تحسبها آجلة (M-099).
                # `wht_rate` **ليس** مجمّدًا: خصم المنبع يتحدد من بيانات
                # المورّد على الفاتورة، لا من البوليصة — قاعدة مراجعة ١٦/١٢
                # وتستها بالاسم (`test_withholding_rate_still_settable_before_posting`).
                "payment_method",
                "treasury_account",
            }.intersection(validated_data)
            if frozen or lines_data is not None or adjustments_data is not None:
                raise serializers.ValidationError(
                    "الفاتورة منشأة من "
                    + " و".join(linked)
                    + " — لا يمكن تعديل عميلها أو بنودها أو عملتها أو تاريخها أو فرعها أو خصمها"
                    " أو سعر صرفها أو طريقة دفعها أو حساب تحصيلها أو بنود إضافتها."
                    " ألغِها وأنشئها من جديد من المستند."
                )
        if lines_data is not None:
            self._assert_price_change_allowed(
                lines_data,
                company=instance.company,
                customer=validated_data.get("customer", instance.customer),
                price_list=validated_data.get("price_list", instance.price_list),
                invoice_date=validated_data.get("invoice_date", instance.invoice_date),
            )
        customer_changed = "customer" in validated_data and validated_data["customer"] != instance.customer
        # الخصم المُدخل بعملة الفاتورة — يُحفظ في discount_total_fc.
        discount_input = validated_data.pop("discount_total", None)
        # سبب فرق السعر اليدوي: حقل كتابة فقط، يُسحب قبل create/setattr.
        manual_reason_input = validated_data.pop("manual_price_discount_reason", "")
        self._assert_document_discount_allowed(
            discount_input,
            lines_data
            if lines_data is not None
            else [
                {"product": line.product, "quantity": line.quantity, "unit_price": line.unit_price}
                for line in instance.lines.all()
            ],
            company=instance.company,
            customer=validated_data.get("customer", instance.customer),
            price_list=validated_data.get("price_list", instance.price_list),
            invoice_date=validated_data.get("invoice_date", instance.invoice_date),
        )
        # تغيير العملة أو التاريخ بلا سعر صريح: سعر الصرف الفعّال،
        # وإن لم يوجد يُرفض التعديل.
        new_currency = validated_data.get("currency", instance.currency)
        if new_currency is not None and ("currency" in validated_data or "invoice_date" in validated_data):
            from currency.services import resolve_rate_for_invoice

            try:
                _, rate = resolve_rate_for_invoice(
                    instance.company,
                    new_currency,
                    validated_data.get("invoice_date", instance.invoice_date),
                    validated_data.get("exchange_rate"),
                )
            except ValueError as exc:
                raise serializers.ValidationError(str(exc))
            validated_data["exchange_rate"] = rate
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            if discount_input is not None:
                instance.discount_total_fc = Decimal(str(discount_input))
            if lines_data is not None:
                if instance.sales_order_id:
                    # بنود المسودة تُعاد بناؤها: حرّر حجز الأمر القديم قبل
                    # الحذف ثم أعد حجزه على الكميات الجديدة بعده، وإلا بقي
                    # الأمر محجوزًا بكمية لا تطابق فاتورته.
                    from .services import _release_order_invoiced

                    # الربط القديم لكل صنف: إعادة الحجز بعده تُبقيه على
                    # سطر الأمر نفسه الذي كانت الفاتورة مربوطة به.
                    _preferred_order_lines = {
                        line.product_id: line.sales_order_line_id
                        for line in instance.lines.all()
                        if line.sales_order_line_id
                    }
                    _release_order_invoiced(instance)
                instance.lines.all().delete()
                price_list_discount_fc = Decimal("0")
                manual_price_gap_fc = Decimal("0")
                line_pricings = []
                for line_data in lines_data:
                    product = line_data["product"]
                    serial_numbers = line_data.pop("serial_numbers", None)
                    pricing = _line_pricing(
                        instance.company,
                        instance.customer,
                        instance.price_list,
                        product,
                        instance.invoice_date,
                        quantity=line_data["quantity"],
                        currency=instance.currency,
                    )
                    if pricing.conflict:
                        raise serializers.ValidationError({"lines": pricing.conflict})
                    if pricing.currency_mismatch:
                        raise serializers.ValidationError({"lines": pricing.currency_mismatch})
                    line_pricings.append(pricing)
                    unit_price = (
                        line_data["unit_price"]
                        if line_data.get("unit_price") is not None
                        else (pricing.unit_price if pricing.unit_price is not None else product.sale_price)
                    )
                    manual_price_gap_fc += _manual_price_gap(
                        pricing,
                        unit_price,
                        line_data["quantity"],
                        unit=line_data.get("unit"),
                        base_unit=getattr(product, "base_unit", None),
                        fallback_price=getattr(product, "sale_price", None),
                    )
                    gross = Decimal(str(line_data["quantity"])) * Decimal(str(unit_price or 0))
                    list_line_discount = pricing.discounts_for(gross)[2]
                    sent_discount = line_data.get("discount_amount")
                    line_discount = list_line_discount if sent_discount is None else Decimal(str(sent_discount))
                    if line_discount < 0:
                        raise serializers.ValidationError({"lines": "خصم البند لا يكون سالبًا."})
                    if line_discount > gross:
                        raise serializers.ValidationError(
                            {"lines": "خصم البند أكبر من قيمته — قلّل الخصم أو ارفع سعر الوحدة."}
                        )
                    price_list_discount_fc += min(line_discount, list_line_discount)
                    line = SalesInvoiceLine.objects.create(
                        invoice=instance,
                        product=product,
                        unit=line_data.get("unit"),
                        quantity=line_data["quantity"],
                        unit_price=unit_price,
                        description=line_data.get("description", ""),
                        tax_rate=line_data.get("tax_rate", product.tax_rate),
                        tax_code=line_data.get("tax_code"),
                        discount_amount=line_discount,
                        batch=line_data.get("batch"),
                    )
                    if serial_numbers:
                        from .tracking import validate_serials_for_sale

                        rows = validate_serials_for_sale(
                            company=instance.company,
                            branch=instance.branch,
                            product=product,
                            serial_numbers=serial_numbers,
                        )
                        for row in rows:
                            InvoiceLineSerial.objects.create(invoice_line=line, serial=row)
                # خصم القائمة على إجمالي المستند بعد إعادة بناء البنود.
                subtotal = sum((line.line_total for line in instance.lines.all()), Decimal("0"))
                effective_list = effective_price_list(
                    company=instance.company,
                    kind="SALE",
                    partner=instance.customer,
                    on_date=instance.invoice_date,
                    explicit=instance.price_list,
                )
                list_document_discount = document_discount(effective_list, subtotal)
                # نفس حفظ مرجع القائمة عند التعديل: فاتورة قديمة بلا مرجع
                # تُعاد بنودها فتُلتقط القائمة التي سعّرتها الآن.
                if instance.price_list_id is None:
                    applied_list = _applied_price_list(line_pricings, effective_list, list_document_discount > 0)
                    if applied_list is not None:
                        instance.price_list = applied_list
                if discount_input is not None:
                    price_list_discount_fc += min(Decimal(str(discount_input)), list_document_discount)
                elif list_document_discount > 0:
                    instance.discount_total_fc = list_document_discount
                    price_list_discount_fc += list_document_discount
                instance.price_list_discount_fc = price_list_discount_fc
                instance.manual_price_discount = manual_price_gap_fc
                if manual_price_gap_fc > 0:
                    from .services import validate_override_reason

                    try:
                        self._manual_price_reason = validate_override_reason(
                            manual_reason_input, label="تخفيض سعر بند عن قائمة الأسعار"
                        )
                    except ValueError as exc:
                        raise serializers.ValidationError({"manual_price_discount_reason": str(exc)})
                if instance.sales_order_id:
                    from .services import _reserve_order_invoiced

                    _reserve_order_invoiced(instance, preferred=_preferred_order_lines)
            if payments_data is not None:
                instance.payments.all().delete()
                for pay_data in payments_data:
                    SalesPayment.objects.create(invoice=instance, **pay_data)
            if adjustments_data is not None or customer_changed:
                try:
                    apply_sales_invoice_adjustments(instance, adjustments_data)
                except ValueError as exc:
                    raise serializers.ValidationError({"adjustments": str(exc)})
            try:
                compute_invoice_totals(instance)
            except ValueError as exc:
                raise serializers.ValidationError(str(exc))
            instance.save()
        return instance


class SalesInvoiceDetailSerializer(SalesInvoiceSerializer):
    """فاتورة البيع بصفحة التفاصيل: قيد الترحيل + بماذا سُدِّدت.

    allocations سطر لكل مستند سداد فعّال (شيك وارد / سند قبض / دفعة على
    الفاتورة / دفعة مقدمة) برقمه وتاريخ سداده ومبلغه — الشاشة تعرضه
    كرابط للمستند صاحبه، والباقي = remaining_amount.
    """

    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    # رقم قيد العكس: الفاتورة المعكوسة تُقرأ بقيدها الأصلي وقيد عكسها معًا.
    reversal_journal_number = serializers.CharField(
        source="reversal_journal_entry.number", read_only=True, default=None
    )
    allocations = serializers.SerializerMethodField()

    class Meta(SalesInvoiceSerializer.Meta):
        fields = [
            *SalesInvoiceSerializer.Meta.fields,
            "journal_number",
            "reversal_journal_number",
            "allocations",
        ]

    def get_allocations(self, obj):
        from .services import sales_invoice_settlements

        return sales_invoice_settlements(obj)


# ---------------------------------------------------------------------------
# عروض الأسعار وأوامر البيع
# ---------------------------------------------------------------------------


class SalesQuotationLineSerializer(NonNegativeLineMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SalesQuotationLine
        fields = [
            "id",
            "product",
            "product_name",
            "quantity",
            "unit_price",
            "tax_rate",
            "discount_amount",
            "line_total",
        ]
        read_only_fields = ["line_total"]
        # السعر قد يأتي من قائمة الأسعار (شريحة الكمية) لا من الواجهة.
        extra_kwargs = {"unit_price": {"required": False}}


class SalesQuotationSerializer(
    LineDiscountTotalMixin, DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    number = serializers.SerializerMethodField()
    lines = SalesQuotationLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = SalesQuotation
        # عرض السعر بلا تاريخ: يُؤخذ تاريخ اليوم بدل رفض المستند كله.
        extra_kwargs = {"branch": {"required": False}, "quotation_date": {"required": False}}
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "number",
            "quotation_date",
            "valid_until",
            "status",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "discount_total",
            "tax_total",
            "total",
            "notes",
            "lines",
            "created_at",
            "price_list",
        ]
        read_only_fields = [
            "company",
            "status",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "tax_total",
            "total",
            "created_at",
        ]

    def validate(self, attrs):
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (default_branch_for_create)
        # وفرع آخر مرفوض إنشاءً وتعديلًا لمستخدم محدود بفرع.
        return default_branch_for_create(self, attrs)

    def create(self, validated_data):
        from .services import compute_quotation_totals

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("العرض يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("quotation_date", clock_today())
        with transaction.atomic():
            company = validated_data["company"]
            quotation = SalesQuotation.objects.create(**validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                SalesQuotationLine.objects.create(
                    quotation=quotation,
                    product=product,
                    quantity=line_data["quantity"],
                    unit_price=line_data["unit_price"]
                    if line_data.get("unit_price") is not None
                    else _price_from_list(
                        company,
                        quotation.customer,
                        quotation.price_list,
                        product,
                        quotation.quotation_date,
                        quantity=line_data["quantity"],
                    ),
                    tax_rate=line_data.get("tax_rate", product.tax_rate),
                    discount_amount=line_data.get("discount_amount") or Decimal("0"),
                )
            compute_quotation_totals(quotation)
            quotation.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        return quotation

    def update(self, instance, validated_data):
        from .services import compute_quotation_totals

        if instance.status not in (
            SalesQuotation.Status.DRAFT,
            SalesQuotation.Status.SENT,
        ):
            raise serializers.ValidationError("لا يمكن تعديل عرض بهذه الحالة.")
        lines_data = validated_data.pop("lines", None)
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            if lines_data is not None:
                instance.lines.all().delete()
                for line_data in lines_data:
                    product = line_data["product"]
                    SalesQuotationLine.objects.create(
                        quotation=instance,
                        product=product,
                        quantity=line_data["quantity"],
                        unit_price=line_data["unit_price"]
                        if line_data.get("unit_price") is not None
                        else _price_from_list(
                            instance.company,
                            instance.customer,
                            instance.price_list,
                            product,
                            instance.quotation_date,
                            quantity=line_data["quantity"],
                        ),
                        tax_rate=line_data.get("tax_rate", product.tax_rate),
                        discount_amount=line_data.get("discount_amount") or Decimal("0"),
                    )
            compute_quotation_totals(instance)
            instance.save()
        return instance


class SalesOrderLineSerializer(NonNegativeLineMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SalesOrderLine
        fields = [
            "id",
            "product",
            "product_name",
            "quantity",
            "invoiced_quantity",
            "delivered_quantity",
            "delivered_cost",
            "delivered_invoiced_quantity",
            "unit_price",
            "tax_rate",
            "discount_amount",
            "line_total",
        ]
        read_only_fields = [
            "line_total",
            "invoiced_quantity",
            "delivered_quantity",
            "delivered_cost",
            "delivered_invoiced_quantity",
        ]
        # السعر قد يأتي من قائمة الأسعار (شريحة الكمية) لا من الواجهة.
        extra_kwargs = {"unit_price": {"required": False}}


class SalesOrderSerializer(
    LineDiscountTotalMixin, DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    number = serializers.SerializerMethodField()
    lines = SalesOrderLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = SalesOrder
        # أمر البيع بلا تاريخ: يُؤخذ تاريخ اليوم بدل رفض المستند كله.
        extra_kwargs = {"branch": {"required": False}, "order_date": {"required": False}}
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "quotation",
            "number",
            "order_date",
            "status",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "discount_total",
            "tax_total",
            "total",
            "notes",
            "lines",
            "created_at",
            "price_list",
        ]
        read_only_fields = [
            "company",
            "status",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "tax_total",
            "total",
            "created_at",
        ]

    def validate(self, attrs):
        # الفرع داخل نطاق المستخدم — إنشاءً وتعديلًا (انظر default_branch_for_create).
        attrs = default_branch_for_create(self, attrs)
        quotation = attrs.get("quotation", getattr(self.instance, "quotation", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if quotation is not None and branch is not None and quotation.branch_id != branch.pk:
            raise serializers.ValidationError({"quotation": "عرض السعر لفرع آخر غير فرع الأمر."})
        return attrs

    def create(self, validated_data):
        from .services import compute_order_totals

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("الأمر يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("order_date", clock_today())
        with transaction.atomic():
            company = validated_data["company"]
            order = SalesOrder.objects.create(**validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                SalesOrderLine.objects.create(
                    order=order,
                    product=product,
                    quantity=line_data["quantity"],
                    unit_price=line_data["unit_price"]
                    if line_data.get("unit_price") is not None
                    else _price_from_list(
                        company,
                        order.customer,
                        order.price_list,
                        product,
                        order.order_date,
                        quantity=line_data["quantity"],
                    ),
                    tax_rate=line_data.get("tax_rate", product.tax_rate),
                    discount_amount=line_data.get("discount_amount") or Decimal("0"),
                )
            compute_order_totals(order)
            order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        return order

    def update(self, instance, validated_data):
        from .services import compute_order_totals

        if instance.status not in (
            SalesOrder.Status.DRAFT,
            SalesOrder.Status.CONFIRMED,
        ):
            raise serializers.ValidationError("لا يمكن تعديل أمر بهذه الحالة.")
        # أمر سُلّم منه جزء لا تُعدَّل كميات بنوده بعدها (الحزمة ب).
        if instance.lines.filter(delivered_quantity__gt=0).exists():
            raise serializers.ValidationError("الأمر سُلّم منه جزء — لا يمكن تعديل بنوده بعد التسليم.")
        lines_data = validated_data.pop("lines", None)
        # أمر بدأت فوترته: إعادة إنشاء البنود تصفّر invoiced_quantity فتُفوتر
        # الكمية نفسها مرتين. تُمنع تعديلات البنود بعد أي فوترة (ولو جزئية).
        if lines_data is not None:
            if not lines_data:
                raise serializers.ValidationError({"lines": "الأمر يحتاج بندًا واحدًا على الأقل."})
            if instance.lines.filter(invoiced_quantity__gt=0).exists():
                raise serializers.ValidationError(
                    {"lines": "الأمر بدأت فوترته — لا يمكن تعديل بنوده؛ ألغِ الفاتورة أولًا."}
                )
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            if lines_data is not None:
                instance.lines.all().delete()
                for line_data in lines_data:
                    product = line_data["product"]
                    SalesOrderLine.objects.create(
                        order=instance,
                        product=product,
                        quantity=line_data["quantity"],
                        unit_price=line_data["unit_price"]
                        if line_data.get("unit_price") is not None
                        else _price_from_list(
                            instance.company,
                            instance.customer,
                            instance.price_list,
                            product,
                            instance.order_date,
                            quantity=line_data["quantity"],
                        ),
                        tax_rate=line_data.get("tax_rate", product.tax_rate),
                        discount_amount=line_data.get("discount_amount") or Decimal("0"),
                    )
            compute_order_totals(instance)
            instance.save()
        return instance


# ---------------------------------------------------------------------------
# مرتجعات المبيعات
# ---------------------------------------------------------------------------


class SalesReturnLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند الفاتورة الأصلية: يُقيَّد بشركة المرتجع عبر فاتورته (SEC-03).
    company_lookups = {"invoice_line": "invoice"}

    product_name = serializers.CharField(source="product.name", read_only=True)
    unit_name = serializers.CharField(source="unit.name", read_only=True)

    class Meta:
        model = SalesReturnLine
        fields = [
            "id",
            "product",
            "product_name",
            "invoice_line",
            "quantity",
            "unit",
            "unit_name",
            "unit_factor",
            "unit_price",
            "tax_rate",
            "discount_amount",
            "line_total",
            "unit_cost",
            "cogs_amount",
            "batch",
            "serial_numbers",
        ]
        read_only_fields = ["line_total", "unit_cost", "cogs_amount", "unit_factor"]

    def validate(self, attrs):
        """أرقام بند المرتجع تُفحص قبل الحفظ — نفس حراسة بنود الفاتورة.

        المرتجع بيمسّ المخزون والذمم والقيد، وكمية أو خصم سالب فيه بيعكس
        اتجاه الحركة بدل أن يُرفض. النسب الافتراضية تُورث من بند الفاتورة
        الأصلية أو الصنف، فتُفحص القيمة الفعّالة لا المرسلة فقط.
        """
        quantity = attrs.get("quantity", getattr(self.instance, "quantity", None))
        if quantity is not None and Decimal(str(quantity)) <= 0:
            raise serializers.ValidationError({"quantity": "كمية المرتجع يجب أن تكون أكبر من صفر."})
        unit_price = attrs.get("unit_price", getattr(self.instance, "unit_price", None))
        if unit_price is not None and Decimal(str(unit_price)) < 0:
            raise serializers.ValidationError({"unit_price": "سعر الوحدة لا يكون سالبًا."})
        product = attrs.get("product", getattr(self.instance, "product", None))
        invoice_line = attrs.get("invoice_line", getattr(self.instance, "invoice_line", None))
        # وحدة السطر ومعاملها من وحدات الصنف — لقطة وقت الإدخال.
        if "unit" in attrs or self.instance is None:
            try:
                unit_obj, factor = resolve_line_unit(product, attrs.get("unit"))
            except ValueError as exc:
                raise serializers.ValidationError({"unit": str(exc)}) from exc
            attrs["unit"] = unit_obj
        tax_rate = attrs.get("tax_rate")
        if tax_rate is None:
            if invoice_line is not None:
                tax_rate = invoice_line.tax_rate
            elif product is not None:
                tax_rate = product.tax_rate
        error = line_tax_rate_error(tax_rate)
        if error:
            raise serializers.ValidationError({"tax_rate": error})
        # بند مرتجع مرتبط ببند فاتورة يعكس ضريبة الفاتورة نفسها (A11):
        # نسبة أعلى من الفاتورة ترد ضريبة لم تُحصَّل، وأقل تترك ضريبة
        # البيع معلقة على العميل.
        if (
            invoice_line is not None
            and attrs.get("tax_rate") is not None
            and Decimal(str(attrs["tax_rate"])) != Decimal(str(invoice_line.tax_rate))
            # صفر = غير محدد: يُورَّث من الفاتورة في الخدمة لا يُرفض.
            and not (Decimal(str(attrs["tax_rate"])) == 0 and Decimal(str(invoice_line.tax_rate)) > 0)
        ):
            raise serializers.ValidationError(
                {
                    "tax_rate": (
                        f"نسبة ضريبة بند المرتجع ({attrs['tax_rate']}%) لا تساوي نسبة ضريبة بند الفاتورة "
                        f"({invoice_line.tax_rate}%) — المرتجع يعكس ضريبة البيع نفسها."
                    )
                }
            )
        discount = attrs.get("discount_amount")
        if discount is not None:
            discount = Decimal(str(discount))
            if discount < 0:
                raise serializers.ValidationError({"discount_amount": "خصم البند لا يكون سالبًا."})
            if quantity is not None and unit_price is not None:
                gross = Decimal(str(quantity)) * Decimal(str(unit_price))
                if discount > gross:
                    raise serializers.ValidationError(
                        {"discount_amount": "خصم البند أكبر من قيمته — قلّل الخصم أو ارفع سعر الوحدة."}
                    )
        return attrs


class SalesReturnPostSerializer(serializers.Serializer):
    """خيارات ترحيل مرتجع البيع — ما يقرأه الخادم من جسم طلب الترحيل.

    الغياب = السلوك القائم (الزائد رصيد دائن على 1100) فلا يتغير أي عميل
    API لا يرسل الحقل. إرساله True يُقيّد الزائد التزام مقدمة (2140).
    """

    excess_to_customer_advance = serializers.BooleanField(required=False, default=False)


class SalesReturnSerializer(
    LineDiscountTotalMixin, DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    # حقول رأس المرتجع التي لها أثر محاسبي أو مستندي: تُقفل بعد الترحيل
    # (الملاحظات ليست منها — تُكتب على المستند المرحّل بحرية).
    POSTED_LOCKED_FIELDS = frozenset(
        {"branch", "customer", "sales_invoice", "price_list", "treasury_account", "return_date", "lines"}
    )

    number = serializers.SerializerMethodField()
    lines = SalesReturnLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    # اسم القائمة كما يُقرأ في شاشة المرتجع — المرتجع الموروث من فاتورة
    # مسعّرة بقائمة يعرض القائمة نفسها بدل رقم داخلي.
    price_list_name = serializers.CharField(source="price_list.name", read_only=True, default=None)
    # رقم القيد كما يقرأه المحاسب — صفحة عرض المرتجع تفتح به قيد اليومية.
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    # الزائد فوق رصيد العميل الذي سيُقيَّد دفعة مقدمة (2140) إن اختاره
    # المحاسب عند الترحيل. من الخادم لأن الشاشة لا تعرف متبقي الفاتورة بعد
    # الإيصالات والمرتجعات السابقة، وnull = لا زائد (أو لا فاتورة/رد نقدي).
    excess_to_advance_amount = serializers.SerializerMethodField()

    def get_excess_to_advance_amount(self, obj):
        from retail.services import sales_return_excess_to_advance_preview

        return sales_return_excess_to_advance_preview(obj)

    class Meta:
        model = SalesReturn
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "sales_invoice",
            "price_list",
            "price_list_name",
            "treasury_account",
            "number",
            "return_date",
            "status",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "discount_total",
            "adjustments_total",
            "adjustments_tax_total",
            "adjustments_detail",
            "tax_total",
            "total",
            "journal_entry",
            "journal_number",
            "excess_to_advance_amount",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "subtotal",
            "gross_line_subtotal",
            "line_discount_total",
            "adjustments_total",
            "adjustments_tax_total",
            "adjustments_detail",
            "tax_total",
            "total",
            "journal_entry",
            "journal_number",
            "created_at",
        ]
        # المرتجع بلا تاريخ: يُؤخذ تاريخ اليوم بدل رفض المستند كله.
        extra_kwargs = {"branch": {"required": False}, "return_date": {"required": False}}

    def validate(self, attrs):
        # فرع المرتجع = فرع الفاتورة الأصلية (إنشاءً وتعديلًا)؛ الخدمة
        # تعيد الفحص عند الترحيل حارسًا أخيرًا قبل أي حركة مخزون.
        attrs = default_branch_for_create(self, attrs)
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        invoice = attrs.get("sales_invoice", getattr(self.instance, "sales_invoice", None))
        message = "فرع المرتجع لا يطابق فرع الفاتورة الأصلية — يُردّ المرتجع على فرع البيع نفسه."
        if branch is not None and invoice is not None and invoice.branch_id != branch.pk:
            raise serializers.ValidationError({"branch": message})
        # العميل طرف المرتجع: مرتجع على فاتورة عميل آخر يخصم ذمة من لم يبع له
        # أحد ويردّ مبلغًا لغيره — يُرفض قبل أي حفظ.
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        if invoice is not None and customer is not None and invoice.customer_id != customer.pk:
            raise serializers.ValidationError(
                {"customer": "عميل المرتجع لا يطابق عميل الفاتورة الأصلية — يُردّ المرتجع على عميل البيع نفسه."}
            )
        invoiced_products = {}
        if invoice is not None:
            for invoice_line in invoice.lines.all():
                invoiced_products[invoice_line.product_id] = invoiced_products.get(
                    invoice_line.product_id, Decimal("0")
                ) + Decimal(str(invoice_line.quantity))
        for line in attrs.get("lines", []):
            invoice_line = line.get("invoice_line")
            if branch is not None and invoice_line is not None and invoice_line.invoice.branch_id != branch.pk:
                raise serializers.ValidationError({"branch": message})
            if invoice_line is not None and invoice is not None and invoice_line.invoice_id != invoice.pk:
                raise serializers.ValidationError({"lines": "بند الفاتورة الأصلي لا ينتمي لفاتورة هذا المرتجع."})
            if invoice_line is not None and line.get("unit_price") is not None:
                # سعر حر في المرتجع: بند بِيع بـ100 يُردّ بـ1000 يخرج نقدًا
                # بلا مقابل. السعر في المرتجع لا يتجاوز سعر بند الفاتورة
                # الأصلية (الأقل مسموح: ردّ جزئي)، ولا يُقبل النقص بالخطأ.
                # بند الخدمة مستثنى كما في الخدمة: مرتجعه بالمال وسقفه
                # قيمة البند كلها (M-094)، لا سعر الوحدة الاسمي.
                if not invoice_line.product.is_service and Decimal(str(line["unit_price"])) > invoice_line.unit_price:
                    raise serializers.ValidationError(
                        {"lines": "سعر الوحدة في المرتجع يتجاوز سعر بند الفاتورة الأصلية — لا يُردّ أكثر مما بيع."}
                    )
            if invoice_line is not None and line.get("product") is not None:
                if invoice_line.product_id != line["product"].pk:
                    raise serializers.ValidationError(
                        {"lines": "بند الفاتورة الأصلي لا يخص منتج البند — لا يمكن ردّ منتج آخر على الفاتورة."}
                    )
            elif invoice is not None and line.get("product") is not None:
                # بند غير مرتبط ببند فاتورة: منتجه يجب أن يكون قد بِيع فعلًا
                # على هذه الفاتورة، وإلا عاد للمخزون ما لم يخرج منها.
                product = line["product"]
                if product.pk not in invoiced_products:
                    raise serializers.ValidationError(
                        {"lines": f"المنتج {product.name} ليس في الفاتورة الأصلية — لا يمكن ردّه عليها."}
                    )
                quantity = Decimal(str(line.get("quantity") or 0))
                if quantity > invoiced_products[product.pk]:
                    raise serializers.ValidationError(
                        {
                            "lines": (
                                f"كمية المرتجع من {product.name} ({quantity}) تتجاوز الكمية المباعة "
                                f"({invoiced_products[product.pk]})."
                            )
                        }
                    )
        return attrs

    def update(self, instance, validated_data):
        # المرتجع المرحّل: كل حقل له أثر محاسبي أو مستندي مقفل. ترحيله أثّر في
        # الدفاتر والمخزون (عكس إيراد الفاتورة وضريبتها، خصم ذمة العميل، ورد
        # النقد من الخزينة)، فكان تغيير عميله أو فاتورته الأصلية أو حساب رد
        # المبلغ أو تاريخه أو قائمته بعده يحرّك ورقة المستند وحدها ويترك القيد
        # والحركة على حالهما — كشف العميل لا يطابق مستنده ولا يعرف أحد من أي
        # قيد جاء الفرق. التصحيح: عكس المرتجع وإنشاء غيره.
        #
        # الملاحظات وحدها تبقى مفتوحة: لا تدخل في قيد ولا في حركة مخزون،
        # والمستخدم يحتاج أن يكتب على المستند المرحّل سببه أو مرجعه (قاعدة
        # أحمد: المستند المرحّل يُفتح ويُكتب عليه في غير ما يمسّ الحسابات).
        if instance.status != SalesReturn.Status.DRAFT:
            locked = self.POSTED_LOCKED_FIELDS.intersection(validated_data)
            if locked:
                raise serializers.ValidationError(
                    "لا يمكن تعديل بيانات مرتجع بيع بعد ترحيله — اعكسه وأنشئ مرتجعًا جديدًا."
                    " التعديل المتاح بعد الترحيل هو الملاحظات."
                )
        # واجهة المرتجع لا تعدّل البنود (تعديلها يعيد حساب الإجماليات والتتبّع):
        # رفض واضح بدل خطأ 500، والتعديل المتاح رأس المستند فقط.
        if "lines" in validated_data:
            raise serializers.ValidationError(
                {"lines": "تعديل بنود المرتجع غير مدعوم — احذف المسودة وأنشئ مرتجعًا جديدًا."}
            )
        return super().update(instance, validated_data)

    def create(self, validated_data):
        from .services import compute_return_totals

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("المرتجع يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("return_date", clock_today())
        # مرجع القائمة على المرتجع: مرتجع فاتورة مسعّرة بقائمة يحمل قائمتها
        # (أسعار بنوده هي أسعار بنود الفاتورة نفسها)، فلا يُترك المستند بلا
        # أثر يوضّح من أي قائمة جاء السعر. الفاتورة الأصلية تأتي على الرأس
        # صراحةً، أو تُحلّ من بند الفاتورة المرتبط حين يُبنى المرتجع ببند
        # `invoice_line` وحده بلا `sales_invoice` — وقائمة الفاتورة المحلولة
        # هي قائمة المرتجع في الحالتين. المرتجع المستقل بلا فاتورة يبقى
        # بلا قائمة كما هو، وبنود من فواتير مختلفة لا قائمة واحدة تحكمها
        # فلا تخمين.
        if validated_data.get("price_list") is None:
            invoice = validated_data.get("sales_invoice")
            if invoice is None:
                line_invoice_ids = {line["invoice_line"].invoice_id for line in lines_data if line.get("invoice_line")}
                if len(line_invoice_ids) == 1:
                    invoice = next(line["invoice_line"].invoice for line in lines_data if line.get("invoice_line"))
            if invoice is not None:
                validated_data["price_list"] = invoice.price_list
        with transaction.atomic():
            sales_return = SalesReturn.objects.create(**validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                invoice_line = line_data.get("invoice_line")
                SalesReturnLine.objects.create(
                    sales_return=sales_return,
                    product=product,
                    invoice_line=invoice_line,
                    unit=line_data.get("unit"),
                    quantity=line_data["quantity"],
                    unit_price=line_data["unit_price"]
                    if line_data.get("unit_price") is not None
                    else (invoice_line.unit_price if invoice_line else product.sale_price),
                    tax_rate=line_data.get(
                        "tax_rate",
                        invoice_line.tax_rate if invoice_line else product.tax_rate,
                    ),
                    discount_amount=line_data.get("discount_amount") or Decimal("0"),
                    unit_cost=invoice_line.unit_cost if invoice_line else Decimal("0"),
                    batch=line_data.get("batch"),
                    serial_numbers=line_data.get("serial_numbers") or [],
                )
            try:
                compute_return_totals(sales_return)
            except ValueError as exc:
                # إجمالي مرتجع غير منطقي: رفض 400 برسالة الخدمة بدل 500.
                raise serializers.ValidationError(str(exc))
            sales_return.save(
                update_fields=[
                    "subtotal",
                    "discount_total",
                    "adjustments_total",
                    "adjustments_tax_total",
                    "adjustments_detail",
                    "tax_total",
                    "total",
                    # لقطة العملة الأجنبية: compute_return_totals يحسبها،
                    # وإغفالها هنا كان يترك المرتجع الأجنبي بلا سعر صرف
                    # ولا إجماليات بعملة الفاتورة في قاعدة البيانات.
                    "exchange_rate",
                    "subtotal_fc",
                    "discount_total_fc",
                    "tax_total_fc",
                    "adjustments_tax_total_fc",
                    "total_fc",
                ]
            )
        return sales_return


# ---------------------------------------------------------------------------
# استبدال منتج (بند هـ٣)
# ---------------------------------------------------------------------------


class ProductExchangeLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند الفاتورة الأصلية: يُقيَّد بشركة المستند عبر فاتورته.
    company_lookups = {"invoice_line": "invoice"}

    product_name = serializers.CharField(source="product.name", read_only=True)
    unit_name = serializers.CharField(source="unit.name", read_only=True)

    class Meta:
        model = ProductExchangeLine
        fields = [
            "id",
            "side",
            "product",
            "product_name",
            "invoice_line",
            "quantity",
            "unit",
            "unit_name",
            "unit_factor",
            "unit_price",
            "tax_rate",
            "line_total",
        ]
        read_only_fields = ["line_total", "unit_factor"]

    def validate(self, attrs):
        quantity = attrs.get("quantity", getattr(self.instance, "quantity", None))
        if quantity is not None and Decimal(str(quantity)) <= 0:
            raise serializers.ValidationError({"quantity": "كمية بند الاستبدال يجب أن تكون أكبر من صفر."})
        unit_price = attrs.get("unit_price", getattr(self.instance, "unit_price", None))
        if unit_price is not None and Decimal(str(unit_price)) < 0:
            raise serializers.ValidationError({"unit_price": "سعر الوحدة لا يكون سالبًا."})
        tax_rate = attrs.get("tax_rate", getattr(self.instance, "tax_rate", None))
        if tax_rate is not None and (
            Decimal(str(tax_rate)) < 0 or Decimal(str(tax_rate)) > Decimal(str(MAX_LINE_TAX_RATE))
        ):
            raise serializers.ValidationError({"tax_rate": "نسبة الضريبة خارج النطاق المسموح."})
        return attrs


class ProductExchangeSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """مستند استبدال: مرتجع + بديل، والفرق وحده يُحصَّل أو يُرد."""

    number = serializers.SerializerMethodField()
    lines = ProductExchangeLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    sales_invoice_number = serializers.CharField(source="sales_invoice.number", read_only=True)
    sales_return_number = serializers.CharField(source="sales_return.number", read_only=True, default=None)
    replacement_invoice_number = serializers.CharField(
        source="replacement_invoice.number", read_only=True, default=None
    )
    receipt_number = serializers.CharField(source="receipt.number", read_only=True, default=None)

    class Meta:
        model = ProductExchange
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "sales_invoice",
            "sales_invoice_number",
            "treasury_account",
            "number",
            "exchange_date",
            "status",
            "returned_subtotal",
            "returned_tax_total",
            "returned_total",
            "replacement_subtotal",
            "replacement_tax_total",
            "replacement_total",
            "difference",
            "sales_return",
            "sales_return_number",
            "replacement_invoice",
            "replacement_invoice_number",
            "receipt",
            "receipt_number",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "returned_subtotal",
            "returned_tax_total",
            "returned_total",
            "replacement_subtotal",
            "replacement_tax_total",
            "replacement_total",
            "difference",
            "sales_return",
            "replacement_invoice",
            "receipt",
            "created_at",
        ]
        extra_kwargs = {
            "branch": {"required": False},
            "exchange_date": {"required": False},
            # العميل يأتي من الفاتورة الأصلية إن لم يُرسل.
            "customer": {"required": False},
        }

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        invoice = attrs.get("sales_invoice", getattr(self.instance, "sales_invoice", None))
        if invoice is None:
            raise serializers.ValidationError({"sales_invoice": "الاستبدال يحتاج الفاتورة الأصلية."})
        if invoice.status != SalesInvoice.Status.POSTED:
            raise serializers.ValidationError(
                {"sales_invoice": "الفاتورة الأصلية غير مرحّلة — لا يُستبدل على فاتورة لم تدخل الدفاتر."}
            )
        if branch is not None and invoice.branch_id != branch.pk:
            raise serializers.ValidationError(
                {"branch": "فرع الاستبدال لا يطابق فرع الفاتورة الأصلية — يُستبدل على فرع البيع نفسه."}
            )
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        if customer is not None and invoice.customer_id != customer.pk:
            raise serializers.ValidationError(
                {"customer": "عميل الاستبدال لا يطابق عميل الفاتورة الأصلية — يُستبدل على عميل البيع نفسه."}
            )
        # فرع المستند من الفاتورة حين لا يُرسل صريحًا.
        if branch is None and invoice.branch_id is not None:
            attrs["branch"] = invoice.branch
        lines = attrs.get("lines", [])
        if lines:
            sides = {line.get("side") for line in lines}
            if ProductExchangeLine.Side.RETURNED not in sides:
                raise serializers.ValidationError({"lines": "أضف الصنف المُرتجع — الاستبدال يبدأ بردّ صنف."})
            if ProductExchangeLine.Side.REPLACEMENT not in sides:
                raise serializers.ValidationError({"lines": "أضف الصنف البديل — العميل يستلم صنفًا آخر."})
            invoiced = {}
            for invoice_line in invoice.lines.all():
                invoiced[invoice_line.product_id] = invoiced.get(invoice_line.product_id, Decimal("0")) + Decimal(
                    str(invoice_line.quantity)
                )
            for line in lines:
                if line.get("side") != ProductExchangeLine.Side.RETURNED:
                    continue
                product = line.get("product")
                invoice_line = line.get("invoice_line")
                if invoice_line is not None:
                    if invoice_line.invoice_id != invoice.pk:
                        raise serializers.ValidationError(
                            {"lines": "بند الفاتورة الأصلية لا ينتمي لفاتورة هذا الاستبدال."}
                        )
                    if product is not None and invoice_line.product_id != product.pk:
                        raise serializers.ValidationError(
                            {"lines": "بند الفاتورة الأصلية لا يخص منتج البند — لا يُستبدل منتج بآخر مكانه."}
                        )
                    continue
                if product is not None and product.pk not in invoiced:
                    raise serializers.ValidationError(
                        {"lines": f"المنتج {product.name} ليس في الفاتورة الأصلية — لا يمكن ردّه عليها."}
                    )
        return attrs

    def create(self, validated_data):
        from .services import compute_exchange_totals

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("الاستبدال يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("exchange_date", clock_today())
        validated_data.setdefault("customer", validated_data["sales_invoice"].customer)
        with transaction.atomic():
            exchange = ProductExchange.objects.create(**validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                invoice_line = line_data.get("invoice_line")
                side = line_data["side"]
                # طرف المرتجع يرث سعر بند الفاتورة وضريبته — المرتجع يعكس
                # البيع، فلا يُردّ بسعر آخر بلا قصد صريح من الشاشة.
                unit_price = line_data.get("unit_price")
                if unit_price is None:
                    unit_price = invoice_line.unit_price if invoice_line else product.sale_price
                tax_rate = line_data.get("tax_rate")
                if tax_rate is None or (Decimal(str(tax_rate)) == 0 and invoice_line is not None):
                    tax_rate = invoice_line.tax_rate if invoice_line else product.tax_rate
                if side == ProductExchangeLine.Side.RETURNED and invoice_line is not None:
                    if not product.is_service and Decimal(str(unit_price)) > invoice_line.unit_price:
                        raise serializers.ValidationError(
                            {"lines": "سعر الوحدة في المرتجع يتجاوز سعر بند الفاتورة الأصلية — لا يُردّ أكثر مما بيع."}
                        )
                ProductExchangeLine.objects.create(
                    exchange=exchange,
                    side=side,
                    product=product,
                    invoice_line=invoice_line,
                    unit=line_data.get("unit"),
                    quantity=line_data["quantity"],
                    unit_price=unit_price,
                    tax_rate=tax_rate,
                )
            compute_exchange_totals(exchange)
            exchange.save(
                update_fields=[
                    "returned_subtotal",
                    "returned_tax_total",
                    "returned_total",
                    "replacement_subtotal",
                    "replacement_tax_total",
                    "replacement_total",
                    "difference",
                ]
            )
        return exchange

    def update(self, instance, validated_data):
        # المسودة تُعدَّل في رأسها فقط؛ تعديل البنود يعيد حساب الإجماليات
        # والفرق، فيُرفض بوضوح ويُعاد إنشاء المستند.
        if "lines" in validated_data:
            raise serializers.ValidationError(
                {"lines": "تعديل بنود الاستبدال غير مدعوم — احذف المسودة وأنشئ استبدالًا جديدًا."}
            )
        if instance.status != ProductExchange.Status.DRAFT:
            raise serializers.ValidationError({"detail": "لا يُعدَّل استبدال مرحّل — اعكسه بدلًا من تعديله."})
        return super().update(instance, validated_data)


# ---------------------------------------------------------------------------
# إيصالات العملاء
# ---------------------------------------------------------------------------


class ReceiptAllocationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)

    class Meta:
        model = ReceiptAllocation
        fields = ["id", "receipt", "invoice", "invoice_number", "amount", "amount_fc", "settled_base"]
        read_only_fields = ["receipt"]


class CustomerReceiptSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    # بند ١: العميل قد يكون عنده مقدمة متاحة غير مخصصة — القبض لا يُمنع
    # (قرار أحمد: «لا توقفني»)، لكن الرد يحمل تحذيرًا صريحًا ومقدار المقدمة
    # حتى لا يتكرر التحصيل صامتًا: النقد يُقبض والقديم يبقى رصيدًا دائنًا.
    available_advances = serializers.SerializerMethodField()
    warnings = serializers.SerializerMethodField()
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)

    def _open_advances(self, obj):
        """المقدمات المتاحة (غير المستهلكة) لعميل الإيصال."""
        from .models import CustomerAdvance

        if obj.customer_id is None:
            return []
        exhausted = (
            CustomerAdvance.Status.ALLOCATED,
            CustomerAdvance.Status.REFUNDED,
            CustomerAdvance.Status.REVERSED,
        )
        rows = []
        for advance in CustomerAdvance.objects.filter(company_id=obj.company_id, customer_id=obj.customer_id).exclude(
            status__in=exhausted
        ):
            remaining = (
                (advance.amount or Decimal("0"))
                - (advance.recognized_amount or Decimal("0"))
                - (advance.allocated_amount or Decimal("0"))
                - (advance.refunded_amount or Decimal("0"))
            )
            if remaining > 0:
                rows.append(
                    {
                        "id": advance.pk,
                        "number": advance.number,
                        "amount": str(remaining.quantize(Decimal("0.01"))),
                        "date": str(advance.advance_date),
                    }
                )
        return rows

    def get_available_advances(self, obj):
        return self._open_advances(obj)

    def get_warnings(self, obj):
        rows = self._open_advances(obj)
        if not rows:
            return []
        total = sum((Decimal(row["amount"]) for row in rows), Decimal("0"))
        numbers = "، ".join(f"{row['number']} ({row['amount']})" for row in rows)
        return [
            f"العميل عنده مقدمة غير مخصصة {total} — {numbers}. "
            "خصصها على الفاتورة بدل قبض نقدي جديد، وإلا بقيت رصيدًا دائنًا."
        ]

    # التخصيصات المخزَّنة على فواتير محددة (الحزمة ب) — تُقرأ هنا،
    # وتُكتب كقائمة [{invoice, amount}] عند الإنشاء.
    allocations = ReceiptAllocationSerializer(many=True, read_only=True)
    allocations_input = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
    )
    # توزيع يدوي: المستخدم اختار الفواتير بنفسه، فالباقي غير الموزَّع يبقى
    # على حساب العميل بدل توزيع FIFO تلقائي على فواتير لم يخترها.
    manual_allocations = serializers.BooleanField(write_only=True, required=False, default=False)
    # نسبة ضريبة المخرجات على الزائد عن المستحق (الدفعة المقدمة): اختيارية —
    # بلاها تُستنبط من الفواتير المخصصة أو من نوع توريد العميل.
    tax_rate = serializers.DecimalField(
        max_digits=5, decimal_places=2, write_only=True, required=False, allow_null=True
    )
    idempotency_key = serializers.CharField(
        write_only=True, required=False, allow_blank=True, allow_null=True, max_length=64
    )
    # قيد الإيصال هو قيد حركة الخزينة التي أنشأها؛ رقمه للعرض والربط فقط.
    journal_number = serializers.SerializerMethodField()
    # تنبيه القبض الزائد عن المستحق (صار دفعة مقدمة) — يُقرأ من الكائن
    # عند الإنشاء فقط، فلا يظهر على إيصال قديم بلا سبب.
    warning_ar = serializers.SerializerMethodField()

    class Meta:
        model = CustomerReceipt
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "treasury_account",
            "treasury_account_name",
            "treasury_transaction",
            "number",
            "receipt_date",
            "amount",
            "currency",
            "exchange_rate",
            "amount_fc",
            "tax_rate",
            "notes",
            "created_at",
            "status",
            "reversal_entry",
            "journal_number",
            "warning_ar",
            "allocations",
            "available_advances",
            "warnings",
            "allocations_input",
            "manual_allocations",
            "idempotency_key",
        ]
        read_only_fields = ["company", "number", "treasury_transaction", "created_at", "status", "reversal_entry"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        # المبلغ غير إلزامي في الطلب: قبض بعملة أجنبية قد يُرسل مبلغه
        # الأجنبي وسعره وحدهما، والخدمة تشتق الأساسي منهما.
        extra_kwargs = {"branch": {"required": False}, "amount": {"required": False}}

    def get_warning_ar(self, obj):
        return getattr(obj, "warning_ar", "") or ""

    def get_journal_number(self, obj):
        entry = getattr(getattr(obj, "treasury_transaction", None), "journal_entry", None)
        return getattr(entry, "number", None)

    def validate(self, attrs):
        # عزل الفروع: تخصيص التحصيل لا يعبر إلى فاتورة فرع آخر،
        # وإلا اختفى أثره من أعمار ديون فرع الفاتورة. الخدمة تعيد
        # الفحص عند الإنشاء حارسًا أخيرًا.
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        allocations = attrs.get("allocations_input")
        invoice_ids = []
        if allocations is not None:
            invoice_ids = [item.get("invoice") or item.get("invoice_id") for item in allocations]
        elif self.instance is not None and "branch" in attrs:
            invoice_ids = list(self.instance.allocations.values_list("invoice_id", flat=True))
        if invoice_ids:
            if branch is None and self.instance is None:
                request = self.context.get("request")
                if request is not None:
                    from core.permissions import branch_from_request

                    branch = branch_from_request(request)
                    if branch is not None:
                        attrs["branch"] = branch
            if branch is None:
                raise serializers.ValidationError({"allocations_input": "حدد فرع الإيصال قبل تخصيصه على فواتير."})
            try:
                invoices = SalesInvoice.objects.filter(pk__in=invoice_ids, company=branch.company)
                invoice_branches = dict(invoices.values_list("pk", "branch_id"))
            except (TypeError, ValueError):
                invoice_branches = {}
            for invoice_id in invoice_ids:
                try:
                    invoice_branch_id = invoice_branches.get(int(invoice_id))
                except (TypeError, ValueError):
                    invoice_branch_id = None
                if invoice_branch_id is not None and invoice_branch_id != branch.pk:
                    raise serializers.ValidationError(
                        {
                            "allocations_input": (
                                "فرع فاتورة في التخصيصات لا يطابق فرع الإيصال — لا يُخصَّص تحصيل فرع على فاتورة فرع آخر."
                            )
                        }
                    )
        return attrs

    def create(self, validated_data):
        from .services import create_customer_receipt

        company = validated_data.pop("company", None) or self.context["request"].user.company
        allocations = validated_data.pop("allocations_input", None)
        manual_allocations = validated_data.pop("manual_allocations", False)
        idempotency_key = validated_data.pop("idempotency_key", "") or ""
        return create_customer_receipt(
            company=company,
            branch=validated_data["branch"],
            customer=validated_data["customer"],
            treasury_account=validated_data["treasury_account"],
            amount=validated_data.get("amount"),
            currency=validated_data.get("currency"),
            exchange_rate=validated_data.get("exchange_rate"),
            amount_fc=validated_data.get("amount_fc"),
            receipt_date=validated_data.get("receipt_date"),
            notes=validated_data.get("notes", ""),
            allocations=allocations,
            created_by=self.context["request"].user,
            manual_allocations=manual_allocations,
            idempotency_key=idempotency_key,
            tax_rate=validated_data.get("tax_rate"),
        )


# ---------------------------------------------------------------------------
# تحويلات وتسويات المخزون
# ---------------------------------------------------------------------------


class StockTransferLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    in_transit_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)

    class Meta:
        model = StockTransferLine
        fields = [
            "id",
            "product",
            "product_name",
            "quantity",
            "unit_cost",
            "batch",
            "serial_numbers",
            "shipped_quantity",
            "received_quantity",
            "in_transit_quantity",
            "shipped_batches",
            "received_serial_numbers",
        ]
        read_only_fields = [
            "unit_cost",
            "shipped_quantity",
            "received_quantity",
            "in_transit_quantity",
            "shipped_batches",
            "received_serial_numbers",
        ]


class StockTransferSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = StockTransferLineSerializer(many=True)
    from_branch_name = serializers.CharField(source="from_branch.name", read_only=True)
    to_branch_name = serializers.CharField(source="to_branch.name", read_only=True)
    from_warehouse_name = serializers.CharField(source="from_warehouse.name", read_only=True)
    to_warehouse_name = serializers.CharField(source="to_warehouse.name", read_only=True)
    transit_warehouse_name = serializers.CharField(source="transit_warehouse.name", read_only=True)

    class Meta:
        model = StockTransfer
        fields = [
            "id",
            "company",
            "from_branch",
            "from_branch_name",
            "to_branch",
            "to_branch_name",
            "from_warehouse",
            "from_warehouse_name",
            "to_warehouse",
            "to_warehouse_name",
            "transit_warehouse",
            "transit_warehouse_name",
            "number",
            "transfer_date",
            "shipped_date",
            "status",
            "has_discrepancy",
            "reversal_of",
            "reversal_reason",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "transit_warehouse",
            "shipped_date",
            "has_discrepancy",
            "reversal_of",
            "reversal_reason",
            "created_at",
        ]

    def validate(self, attrs):
        from_branch = attrs.get("from_branch", getattr(self.instance, "from_branch", None))
        to_branch = attrs.get("to_branch", getattr(self.instance, "to_branch", None))
        from_warehouse = attrs.get("from_warehouse", getattr(self.instance, "from_warehouse", None))
        to_warehouse = attrs.get("to_warehouse", getattr(self.instance, "to_warehouse", None))
        if from_branch is not None and from_branch == to_branch:
            # داخل الفرع نفسه: مسموح فقط بمخزنين مختلفين صراحةً
            # (نقل بين مخزني الفرع — خطوة واحدة أو خطوتان).
            if from_warehouse is None or to_warehouse is None or from_warehouse.pk == to_warehouse.pk:
                raise serializers.ValidationError("تحويل داخل الفرع نفسه يحتاج مخزنين مختلفين للمصدر والوجهة.")
        if from_warehouse is not None and from_branch is not None and from_warehouse.branch_id != from_branch.pk:
            raise serializers.ValidationError("مخزن المصدر لا ينتمي إلى فرع المصدر.")
        if to_warehouse is not None and to_branch is not None and to_warehouse.branch_id != to_branch.pk:
            raise serializers.ValidationError("مخزن الوجهة لا ينتمي إلى فرع الوجهة.")
        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        if instance.status != StockTransfer.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل تحويل بعد ترحيله أو شحنه.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if lines_data is not None:
            instance.lines.all().delete()
            for line_data in lines_data:
                StockTransferLine.objects.create(transfer=instance, **line_data)
        return instance

    def create(self, validated_data):

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("التحويل يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("transfer_date", clock_today())
        with transaction.atomic():
            transfer = StockTransfer.objects.create(**validated_data)
            for line_data in lines_data:
                StockTransferLine.objects.create(transfer=transfer, **line_data)
        return transfer


class StockAdjustmentLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # لا تُستعمل إلا كبديل للزيادة حين لا توجد تكلفة من المحرك.
    unit_cost = serializers.DecimalField(max_digits=14, decimal_places=4, min_value=Decimal("0"), required=False)
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = StockAdjustmentLine
        fields = [
            "id",
            "product",
            "product_name",
            "system_quantity",
            "counted_quantity",
            "unit_cost",
            "difference",
            "difference_value",
            "batch",
        ]
        read_only_fields = ["system_quantity", "difference", "difference_value"]


class StockAdjustmentSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = StockAdjustmentLineSerializer(many=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = StockAdjustment
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "kind",
            "reason_kind",
            "warehouse",
            "number",
            "adjustment_date",
            "status",
            "journal_entry",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = ["company", "number", "status", "journal_entry", "created_at"]

    def validate(self, attrs):
        """تسوية مرحّلة/معكوسة لا تُعدَّل من الـAPI.

        كان التعديل يمرّ طالما لم يمسّ حقلًا محميًا في الموديل (مثل تعديل
        الملاحظات)، فينفصل المستند عن قيده ومخزونه. التصحيح بعكس التسوية
        وإنشاء جديدة.
        """
        instance = self.instance
        if instance is not None and instance.status != StockAdjustment.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل تسوية مرحّلة أو معكوسة — اعكس التسوية وأنشئ تسوية جديدة.")
        return attrs

    @staticmethod
    def _system_quantity(*, company, branch, product, batch, warehouse=None):
        """الرصيد الدفتري لبند التسوية.

        الدفتري = مجموع أرصدة الفرع (نفس نطاق مقارنة الترحيل في الخدمة)
        لا صف Stock واحد: منتج له رصيد في أكثر من مخزن كان أول صف أصغر
        من المجموع فيُرفض الترحيل دائمًا برسالة «تغيّر الرصيد الدفتري منذ
        الجرد». وبند تشغيلة: الدفتري رصيد التشغيلة وحدها (نفس ما تقارنه
        الخدمة عند الترحيل).
        """
        if batch is not None:
            return batch.quantity
        filters = {"company": company, "branch": branch, "product": product}
        # مخزن صريح على التسوية: الدفتري رصيد ذلك المخزن وحده (نفس نطاق
        # مقارنة الترحيل)، لا إجمالي الفرع — وإلا رُفض الترحيل دائمًا
        # حين يكون للمنتج رصيد في مخزن آخر.
        if warehouse is not None:
            filters["warehouse"] = warehouse
        return Stock.objects.filter(**filters).aggregate(total=Sum("quantity"))["total"] or Decimal("0")

    def create(self, validated_data):

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("التسوية تحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("adjustment_date", clock_today())
        with transaction.atomic():
            adjustment = StockAdjustment.objects.create(**validated_data)
            self._replace_lines(adjustment, lines_data)
        return adjustment

    def _replace_lines(self, adjustment, lines_data):
        """استبدال بنود التسوية وإعادة حساب الرصيد الدفتري لكل بند."""
        adjustment.lines.all().delete()
        for line_data in lines_data:
            product = line_data["product"]
            batch = line_data.get("batch")
            StockAdjustmentLine.objects.create(
                adjustment=adjustment,
                product=product,
                system_quantity=self._system_quantity(
                    company=adjustment.company,
                    branch=adjustment.branch,
                    product=product,
                    batch=batch,
                    warehouse=adjustment.warehouse,
                ),
                counted_quantity=line_data["counted_quantity"],
                unit_cost=line_data.get("unit_cost", Decimal("0")),
                batch=batch,
            )

    def update(self, instance, validated_data):
        """تعديل مسودة عبر الـAPI — بما فيه بنودها.

        بلا هذا التحديث كان إرسال ``lines`` في PUT/PATCH يُسند مدير
        العلاقات إلى حقل النموذج فينفجر بخطأ 500. والمرحّلة لا تُعدَّل
        بنودها (قيدها وحركاتها قائمة): تُرفض برسالة 400 واضحة.
        """
        lines_data = validated_data.pop("lines", None)
        if lines_data is not None:
            if instance.status == StockAdjustment.Status.POSTED:
                raise serializers.ValidationError(
                    {"lines": "لا يمكن تعديل بنود تسوية مرحّلة — لها قيد وحركات مخزون. أنشئ تسوية معاكسة."}
                )
            if not lines_data:
                raise serializers.ValidationError({"lines": "التسوية تحتاج بندًا واحدًا على الأقل."})
        with transaction.atomic():
            instance = super().update(instance, validated_data)
            if lines_data is not None:
                self._replace_lines(instance, lines_data)
        return instance


# ---------------------------------------------------------------------------
# جلسات نقاط البيع
# ---------------------------------------------------------------------------


class PosSessionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # حساب الخزينة (الدرج) إلزامي: وردية بلا درج لا يمكن مطابقتها ولا
    # عدّها، وكان غيابه يتخطى حارس فرع الحساب (M-037).
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(),
        error_messages={"required": "اختر حساب خزينة الوردية (الدرج)."},
    )
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)

    class Meta:
        model = PosSession
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "treasury_account",
            "treasury_account_name",
            "status",
            "opening_balance",
            "opened_at",
            "closed_at",
            "counted_cash",
            "expected_cash",
            "cash_difference",
        ]
        read_only_fields = [
            "company",
            "status",
            "opened_at",
            "closed_at",
            "counted_cash",
            "expected_cash",
            "cash_difference",
        ]
        extra_kwargs = {"branch": {"required": False}}

    def validate(self, attrs):
        # الفرع يُملأ من فرع المستخدم عند الإنشاء، وفرع آخر مرفوض.
        attrs = default_branch_for_create(self, attrs)
        # درج الوردية: رصيد افتتاح غير سالب، وخزينة نقدية تتبع فرع الوردية.
        opening = attrs.get("opening_balance")
        if opening is not None and Decimal(str(opening)) < 0:
            raise serializers.ValidationError({"opening_balance": "رصيد افتتاح الدرج لا يكون سالبًا."})
        treasury = attrs.get("treasury_account")
        branch = attrs.get("branch")
        if treasury is not None:
            if branch is not None and treasury.branch_id is not None and treasury.branch_id != branch.pk:
                raise serializers.ValidationError({"treasury_account": "حساب خزينة الوردية يجب أن يتبع فرعها."})
            if getattr(treasury, "kind", None) != "CASH":
                raise serializers.ValidationError({"treasury_account": "درج نقطة البيع حساب نقدي — لا بنك ولا محفظة."})
        return attrs


# ---------------------------------------------------------------------------
# الحزمة (ب): تشغيلات/سيريالات، أذونات تسليم، جرد فعلي
# ---------------------------------------------------------------------------


class ProductBatchSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = ProductBatch
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "product",
            "product_name",
            "batch_number",
            "expiry_date",
            "quantity",
            "is_expired",
            "created_at",
        ]
        read_only_fields = ["company", "quantity", "created_at"]


class ProductSerialSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = ProductSerial
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "product",
            "product_name",
            "batch",
            "serial_number",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "status", "created_at"]


class DeliveryNoteLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند أمر البيع: يُقيَّد بشركة إذن التسليم عبر أمره (SEC-03).
    company_lookups = {"order_line": "order"}

    product_name = serializers.CharField(source="product.name", read_only=True)
    order_line_product = serializers.CharField(source="order_line.product.name", read_only=True)

    class Meta:
        model = DeliveryNoteLine
        fields = [
            "id",
            "delivery_note",
            "order_line",
            "order_line_product",
            "product",
            "product_name",
            "quantity",
            "batch",
            "serial_numbers",
            "unit_cost",
            "total_cost",
        ]
        read_only_fields = ["delivery_note", "unit_cost", "total_cost"]
        # المنتج مشتق من بند الأمر؛ يُقبل إرساله فقط إن طابقه.
        extra_kwargs = {"product": {"required": False, "allow_null": True}}

    def validate(self, attrs):
        order_line = attrs.get("order_line") or getattr(self.instance, "order_line", None)
        product = attrs.get("product", getattr(self.instance, "product", None))
        if order_line is not None and product is not None and product.pk != order_line.product_id:
            raise serializers.ValidationError({"product": "منتج بند التسليم يجب أن يكون منتج بند أمر البيع نفسه."})
        batch = attrs.get("batch", getattr(self.instance, "batch", None))
        if order_line is not None and batch is not None and batch.product_id != order_line.product_id:
            raise serializers.ValidationError({"batch": "تشغيلة بند التسليم لا تخص منتج بند أمر البيع."})
        return attrs


class DeliveryNoteSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = DeliveryNoteLineSerializer(many=True)
    sales_order_number = serializers.CharField(source="sales_order.number", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    class Meta:
        model = DeliveryNote
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "sales_order",
            "sales_order_number",
            "warehouse",
            "warehouse_name",
            "number",
            "delivery_date",
            "status",
            "journal_entry",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = ["company", "number", "status", "journal_entry", "created_at"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def validate(self, attrs):
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        order = attrs.get("sales_order", getattr(self.instance, "sales_order", None))
        if order is not None:
            company = self._company()
            if company is not None and order.company_id != company.pk:
                raise serializers.ValidationError({"sales_order": "أمر البيع تابع لشركة أخرى."})
            if branch is None:
                branch = order.branch
                if self.instance is None:
                    attrs["branch"] = branch
            elif branch.pk != order.branch_id:
                raise serializers.ValidationError({"branch": "فرع إذن التسليم يجب أن يكون فرع أمر البيع نفسه."})
            if branch.company_id != order.company_id:
                raise serializers.ValidationError({"branch": "فرع إذن التسليم تابع لشركة أخرى."})
            lines = attrs.get("lines")
            if lines is None and self.instance is not None and self.instance.sales_order_id != order.pk:
                raise serializers.ValidationError(
                    {"sales_order": "لا يمكن تغيير أمر البيع دون بنود التسليم التابعة له."}
                )
            for line_data in lines or []:
                order_line = line_data["order_line"]
                if order_line.order_id != order.pk:
                    raise serializers.ValidationError({"lines": "بند إذن التسليم لا ينتمي لأمر البيع المختار."})
                product = line_data.get("product")
                if product is not None and product.pk != order_line.product_id:
                    raise serializers.ValidationError(
                        {"lines": "منتج بند التسليم يجب أن يكون منتج بند أمر البيع نفسه."}
                    )
                if order_line.product.company_id != order.company_id:
                    raise serializers.ValidationError({"lines": "منتج بند أمر البيع تابع لشركة أخرى."})
        if warehouse is not None:
            if order is not None and warehouse.company_id != order.company_id:
                raise serializers.ValidationError({"warehouse": "المستودع من شركة أخرى."})
            if branch is not None and warehouse.branch_id != branch.pk:
                raise serializers.ValidationError({"warehouse": "المستودع لا ينتمي إلى فرع إذن التسليم."})
        return attrs

    def create(self, validated_data):

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("إذن التسليم يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("delivery_date", clock_today())
        with transaction.atomic():
            note = DeliveryNote.objects.create(**validated_data)
            for line_data in lines_data:
                order_line = line_data["order_line"]
                DeliveryNoteLine.objects.create(
                    delivery_note=note,
                    order_line=order_line,
                    product=order_line.product,
                    quantity=line_data["quantity"],
                    batch=line_data.get("batch"),
                    serial_numbers=line_data.get("serial_numbers") or [],
                )
        return note


class StockCountLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    difference = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)

    class Meta:
        model = StockCountLine
        fields = [
            "id",
            "session",
            "product",
            "product_name",
            "batch",
            "batch_number",
            "system_quantity",
            "counted_quantity",
            "difference",
        ]
        read_only_fields = ["session", "system_quantity", "difference"]

    def validate(self, attrs):
        product = attrs.get("product") or getattr(self.instance, "product", None)
        batch = attrs.get("batch", getattr(self.instance, "batch", None))
        if batch is not None and product is not None and batch.product_id != product.pk:
            raise serializers.ValidationError("تشغيلة بند الجرد لا تخص المنتج المختار.")
        if product is not None and product.tracking_mode == Product.TrackingMode.BATCH and batch is None:
            raise serializers.ValidationError("المنتج متتبع بالتشغيلة — حدّد التشغيلة في بند الجرد.")
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # العدّ أعمى: أثناء COUNTING لا تظهر الكمية الدفترية ولا الفرق
        # لأي أحد؛ تظهر في المراجعة فقط (REVIEW فما بعد).
        if instance.session.status == StockCountSession.Status.COUNTING:
            data["system_quantity"] = None
            data["difference"] = None
        return data


class StockCountSessionSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    # البنود قابلة للإرسال عند الإنشاء/التعديل (كانت read_only
    # فتُهمل بصمت وتبقى الجلسة بلا بنود لا يمكن إكمالها).
    lines = StockCountLineSerializer(many=True, required=False)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    # بند ٢٣: جرد مخزن بعينه — اختياري، ووجوده يحصر الجلسة في مخزنه.
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True, default="")
    # عند الإنشاء: قائمة منتجات (أو تشغيلات) للجرد؛ العدّ أعمى —
    # الكمية الدفترية لا تُرسل للعميل عند العدّ (تُحجب في العرض
    # أثناء COUNTING، انظر العرض في views).
    products = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
    )

    class Meta:
        model = StockCountSession
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            # بند ٢٣: المخزن الاختياري للجلسة واسمه — الحقل كان معرَّفًا في
            # الصنف وخارج fields، فيفشل تحميل الـserializer بالكامل.
            "warehouse",
            "warehouse_name",
            "number",
            "count_date",
            "status",
            "adjustment",
            "adjustment_number",
            "adjustment_status",
            "adjustment_journal_entry",
            "notes",
            "lines",
            "products",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "number",
            "status",
            "adjustment",
            "adjustment_number",
            "adjustment_status",
            "created_at",
        ]
        extra_kwargs = {"branch": {"required": False}}

    adjustment_number = serializers.SerializerMethodField()
    adjustment_status = serializers.SerializerMethodField()
    # قيد تسوية الجرد الناتجة عن الجلسة: مرجع واحد قانوني (قيد التسوية)
    # فيُقرأ من التعديل المرتبط بدل حقل مكرر على الجلسة.
    adjustment_journal_entry = serializers.SerializerMethodField()

    def get_adjustment_number(self, obj):
        return obj.adjustment.number if obj.adjustment_id else None

    def get_adjustment_status(self, obj):
        return obj.adjustment.status if obj.adjustment_id else None

    def get_adjustment_journal_entry(self, obj):
        return obj.adjustment.journal_entry_id if obj.adjustment_id else None

    def validate(self, attrs):
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch في العرض
        # لم يعد لازمًا)، وفرع آخر مرفوض إنشاءً وتعديلًا.
        attrs = default_branch_for_create(self, attrs)
        # بند ٢٣: مخزن الجلسة (إن حُدّد) لازم يكون في فرع الجلسة، وإلا جُرد
        # مخزن فرع آخر بأرصدة فرع هذه الجلسة.
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if warehouse is not None and branch is not None and warehouse.branch_id != branch.pk:
            raise serializers.ValidationError({"warehouse": "المخزن ليس في فرع الجلسة."})
        return attrs

    def _create_lines(self, session, lines_data, products_data):
        company = session.company
        for item in products_data:
            product = Product.objects.get(pk=item["product"], company=company)
            batch = None
            if item.get("batch"):
                batch = ProductBatch.objects.get(pk=item["batch"], company=company)
                if batch.product_id != product.pk:
                    raise serializers.ValidationError("تشغيلة بند الجرد لا تخص المنتج المختار.")
                if batch.branch_id != session.branch_id:
                    raise serializers.ValidationError("تشغيلة بند الجرد ليست في فرع الجلسة.")
            if product.tracking_mode == Product.TrackingMode.BATCH and batch is None:
                raise serializers.ValidationError("المنتج متتبع بالتشغيلة — حدّد التشغيلة في بند الجرد.")
            StockCountLine.objects.create(session=session, product=product, batch=batch)
        for line in lines_data:
            product = line["product"]
            if product.company_id != company.pk:
                raise serializers.ValidationError("منتج بند الجرد من شركة أخرى.")
            batch = line.get("batch")
            if batch is not None and batch.company_id != company.pk:
                raise serializers.ValidationError("تشغيلة بند الجرد من شركة أخرى.")
            if batch is not None and batch.product_id != product.pk:
                raise serializers.ValidationError("تشغيلة بند الجرد لا تخص المنتج المختار.")
            if batch is not None and batch.branch_id != session.branch_id:
                raise serializers.ValidationError("تشغيلة بند الجرد ليست في فرع الجلسة.")
            if product.tracking_mode == Product.TrackingMode.BATCH and batch is None:
                raise serializers.ValidationError("المنتج متتبع بالتشغيلة — حدّد التشغيلة في بند الجرد.")
            StockCountLine.objects.create(
                session=session,
                product=product,
                batch=batch,
                counted_quantity=line.get("counted_quantity"),
            )

    def create(self, validated_data):

        products_data = validated_data.pop("products", [])
        lines_data = validated_data.pop("lines", [])
        validated_data.setdefault("count_date", clock_today())
        with transaction.atomic():
            session = StockCountSession.objects.create(**validated_data)
            self._create_lines(session, lines_data, products_data)
        return session

    def update(self, instance, validated_data):
        lines_data = validated_data.pop("lines", None)
        products_data = validated_data.pop("products", None)
        with transaction.atomic():
            session = super().update(instance, validated_data)
            if lines_data is not None or products_data is not None:
                if session.status != StockCountSession.Status.DRAFT:
                    raise serializers.ValidationError("لا تُعدَّل بنود جلسة جرد ليست مسودة.")
                session.lines.all().delete()
                self._create_lines(session, lines_data or [], products_data or [])
        return session


# ---------------------------------------------------------------------------
# تقييم NRV + استلامات تحويل المخزون
# ---------------------------------------------------------------------------


class InventoryValuationAssessmentSerializer(
    DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer
):
    number = serializers.SerializerMethodField()
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)

    class Meta:
        model = InventoryValuationAssessment
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "warehouse",
            "warehouse_name",
            "product",
            "product_name",
            "serial",
            "number",
            "assessment_date",
            "nrv_per_unit",
            "quantity",
            "book_value_before",
            "book_value_after",
            "adjustment_amount",
            "status",
            "journal_entry",
            "journal_number",
            "reversal_journal_entry",
            "notes",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "quantity",
            "book_value_before",
            "book_value_after",
            "adjustment_amount",
            "status",
            "journal_entry",
            "reversal_journal_entry",
            "created_at",
        ]
        extra_kwargs = {"branch": {"required": False}}

    def validate(self, attrs):
        # الفرع يُملأ من فرع المستخدم عند الإنشاء، وفرع آخر مرفوض — وإلا
        # أُنشئت مسودة تقييم على مخزن فرع آخر ثم رُحّلت عليه.
        attrs = default_branch_for_create(self, attrs)
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if warehouse is not None and branch is not None and warehouse.branch_id != branch.pk:
            raise serializers.ValidationError("مخزن التقييم لا ينتمي إلى فرع التقييم.")
        nrv = attrs.get("nrv_per_unit")
        if nrv is not None and nrv < 0:
            raise serializers.ValidationError("صافي القيمة البيعية للوحدة لا يمكن أن يكون سالبًا.")
        return attrs

    def create(self, validated_data):
        validated_data.setdefault("assessment_date", clock_today())
        # الرقم يُمنح عند الترحيل — لا رقم لمسودة تقييم.
        return InventoryValuationAssessment.objects.create(**validated_data)

    def update(self, instance, validated_data):
        if instance.status != InventoryValuationAssessment.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل تقييم NRV بعد ترحيله.")
        return super().update(instance, validated_data)


class StockTransferReceiptLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    transfer_line = serializers.IntegerField(source="transfer_line_id", read_only=True)
    product_name = serializers.CharField(source="transfer_line.product.name", read_only=True)
    quantity_received = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    cumulative_received = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    shortage_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    serial_numbers = serializers.JSONField(read_only=True)


class StockTransferReceiptSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = StockTransferReceiptLineSerializer(many=True, read_only=True)
    transfer_number = serializers.CharField(source="transfer.number", read_only=True)

    class Meta:
        model = StockTransferReceipt
        fields = [
            "id",
            "company",
            "transfer",
            "transfer_number",
            "number",
            "receipt_date",
            "received_by",
            "received_by_name",
            "close_transfer",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = fields


class CustomerAdvanceRecognitionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = CustomerAdvanceRecognition
        fields = ["id", "amount", "recognition_date", "revenue_account_code", "reversed", "notes", "created_at"]
        read_only_fields = fields


class CustomerAdvanceAllocationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """تخصيص دفعة مقدمة على فاتورة (عرض للقراءة فقط)."""

    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    # مين عمل التخصيص: معرّفه واسمه المعروض (الاسم الكامل وإلا اسم الدخول) —
    # التخصيص قرار محاسبي، فالسطر يجب أن يقول صاحبه لا المبلغ وحده.
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)
    created_by_name = serializers.SerializerMethodField()
    # قيد التخصيص نفسه (مدين 2140 / دائن 1100): مستقل عن قيد الفاتورة،
    # فيُفتح من سطر التخصيص لا من الفاتورة.
    journal_entry = serializers.PrimaryKeyRelatedField(read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)

    class Meta:
        model = CustomerAdvanceAllocation
        fields = [
            "id",
            "invoice",
            "invoice_number",
            "amount",
            "allocation_date",
            "origin",
            "settled_fc",
            "settled_base",
            "carrying_settled",
            "reversed",
            "journal_entry",
            "journal_number",
            "notes",
            "created_by",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = fields

    def get_created_by_name(self, obj):
        if obj.created_by_id is None:
            return None
        name = (obj.created_by.get_full_name() or "").strip()
        return name or obj.created_by.username


class CustomerAdvanceRefundSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """رد من دفعة مقدمة (عرض للقراءة فقط)."""

    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)

    class Meta:
        model = CustomerAdvanceRefund
        fields = [
            "id",
            "treasury_account",
            "treasury_account_name",
            "amount",
            "refund_date",
            "reversed",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class CustomerAdvanceSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    # المتبقي الصافي غير المستهلك — رقم العرض. `remaining_amount` إجمالي
    # (أساس مسارات الضريبة)، والاعتراف يستهلك الصافي وحده، فبعد إطفاء
    # الجدول كاملًا يبقى فيه ضريبة الدفعة ظاهرة كأنها متبقٍّ.
    net_unconsumed_amount = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    recognitions = CustomerAdvanceRecognitionSerializer(many=True, read_only=True)
    allocations = CustomerAdvanceAllocationSerializer(many=True, read_only=True)
    refunds = CustomerAdvanceRefundSerializer(many=True, read_only=True)
    ledger_account_code = serializers.SerializerMethodField()
    ledger_account_name = serializers.SerializerMethodField()
    # مستند المصدر كما يُقرأ في الشاشة: زائد مرتجع بيع يظهر بأصل الالتزام.
    # لا يُكتب من الواجهة — يُملأ في خدمة ترحيل المرتجع وحدها.
    source_sales_return_number = serializers.CharField(
        source="source_sales_return.number", read_only=True, default=None
    )
    # بند ٢٧: مفتاح عدم التكرار يُرسل ولا يُعرض في المخرجات.
    idempotency_key = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=64, write_only=True
    )

    class Meta:
        model = CustomerAdvance
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "contract",
            "treasury_account",
            "treasury_account_name",
            "ledger_account",
            "ledger_account_code",
            "ledger_account_name",
            "treasury_transaction",
            "source_sales_return",
            "source_sales_return_number",
            "number",
            "advance_date",
            "amount",
            "tax_rate",
            "tax_amount",
            "recognized_amount",
            "allocated_amount",
            "refunded_amount",
            "lock_auto_allocation",
            "service_start_date",
            "service_months",
            "remaining_amount",
            "net_unconsumed_amount",
            "status",
            "idempotency_key",
            "notes",
            "created_at",
            "recognitions",
            "allocations",
            "refunds",
        ]
        read_only_fields = [
            "company",
            "number",
            "treasury_transaction",
            "source_sales_return",
            "recognized_amount",
            "allocated_amount",
            "refunded_amount",
            "lock_auto_allocation",
            "tax_amount",
            "status",
            "created_at",
            "recognitions",
            "allocations",
            "refunds",
        ]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def get_ledger_account_code(self, obj):
        from .services import DEFERRED_REVENUE_CODE

        return obj.ledger_account.code if obj.ledger_account_id else DEFERRED_REVENUE_CODE

    def get_ledger_account_name(self, obj):
        return obj.ledger_account.name_ar if obj.ledger_account_id else "إيرادات مقدمة من العملاء"

    def validate(self, attrs):
        """عقد الخدمة (MH-008) لعقد نفس العميل وداخل نفس الشركة.

        التخصيص التلقائي للدفعة يعمل داخل عقدها وحده؛ ربط دفعة بعقد
        عميل آخر أو شركة أخرى يضعها في نطاق خاطئ بلا أي خطأ ظاهر.
        """
        attrs = super().validate(attrs)
        contract = attrs.get("contract")
        if contract is None:
            return attrs
        customer = attrs.get("customer")
        if customer is not None and contract.customer_id != customer.pk:
            raise serializers.ValidationError({"contract": "عقد الخدمة يخص عميلًا آخر."})
        request = self.context.get("request")
        company = self.context.get("company") or getattr(getattr(request, "user", None), "company", None)
        if company is not None and contract.company_id != company.pk:
            raise serializers.ValidationError({"contract": "عقد الخدمة يتبع شركة أخرى."})
        return attrs

    def create(self, validated_data):
        from .services import create_customer_advance

        company = validated_data.pop("company", None) or self.context["request"].user.company
        return create_customer_advance(
            company=company,
            branch=validated_data["branch"],
            customer=validated_data["customer"],
            treasury_account=validated_data["treasury_account"],
            amount=validated_data["amount"],
            advance_date=validated_data.get("advance_date"),
            notes=validated_data.get("notes", ""),
            created_by=self.context["request"].user,
            ledger_account=validated_data.get("ledger_account"),
            # عقد الخدمة كان يُقبل في المسلسل ثم يُسقَط هنا: الدفعة تُحفظ
            # بلا عقدها فيتجاوز تخصيصها التلقائي حدود العقد (MH-008).
            contract=validated_data.get("contract"),
            idempotency_key=validated_data.get("idempotency_key") or "",
            # مدة الخدمة كانت تُقبل هنا وتُسقَط: الدفعة تُحفظ بلا بداية
            # ولا شهور، فلا جدول إطفاء يولد ولو أرسلتهما الشاشة.
            service_start_date=validated_data.get("service_start_date"),
            service_months=validated_data.get("service_months"),
            # نسبة ضريبة المخرجات على المقبوض: تُستحق يوم القبض لا يوم الفاتورة.
            tax_rate=validated_data.get("tax_rate"),
        )


class CustomerAdvanceScheduleLineSerializer(serializers.ModelSerializer):
    """سطر إطفاء إيراد مقدم كما تعرضه شاشة الدفعة المقدمة (بند ٢٦)."""

    status_display = serializers.CharField(source="get_status_display", read_only=True)
    recognition_amount = serializers.DecimalField(
        source="recognition.amount", max_digits=14, decimal_places=2, read_only=True
    )

    class Meta:
        model = CustomerAdvanceScheduleLine
        fields = [
            "id",
            "sequence",
            "period_year",
            "period_month",
            "period_end",
            "amount",
            "status",
            "status_display",
            "posted_at",
            "recognition",
            "recognition_amount",
        ]
        read_only_fields = fields


class CustomerAdvanceSchedulePostSerializer(serializers.Serializer):
    """ترحيل سطر إطفاء: إما ``line_id`` أو رقم الشهر ``period_year``/``period_month``."""

    line_id = serializers.IntegerField(required=False)
    period_year = serializers.IntegerField(required=False, min_value=2000, max_value=2100)
    period_month = serializers.IntegerField(required=False, min_value=1, max_value=12)

    def validate(self, attrs):
        if attrs.get("line_id") is None and not (attrs.get("period_year") and attrs.get("period_month")):
            raise serializers.ValidationError("حدد سطر الإطفاء (line_id) أو سنة وشهر السطر.")
        return attrs


class SalesInvoiceReasonSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """سبب إجراء على فاتورة بيع (إلغاء/إرجاع لمسودة/رفض/عكس).

    كان الـView يقرأ `request.data.get("reason", "")` مباشرة: قيمة غير
    نصية تصل إلى الخدمة، وحقول مجهولة تُسقَط بصمت.
    """

    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    # تكلفة الوحدة الصريحة لعكس فاتورة بلا تاريخ تكلفة (حركة صرف أو
    # طبقة) — بدل التخمين بالتكلفة الحالية.
    unit_cost = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True, min_value=Decimal("0.0001")
    )


class SalesInvoiceReverseSerializer(SalesInvoiceReasonSerializer):
    """عكس فاتورة: السبب + تاريخ قيد العكس الاختياري.

    الـView كان يقرأ `entry_date` من `request.data` مباشرة، والمدقق قبله
    كان يرفضه كحقل غير معروف (400) — فلا يمكن عكس فاتورة بتاريخ داخل
    شهرها لو اليوم في شهر آخر، فيقع العكس في الشهر الغلط أو يُرفض لأن
    شهر الفاتورة مقفل إقراره.
    """

    entry_date = serializers.DateField(required=False, allow_null=True)


class SalesInvoicePostSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """ترحيل فاتورة بيع: تجاوز حد الائتمان Boolean صريح، ومخزن/موقع الصرف.

    المخزن اختياري: المفقود يُحلّ إلى المخزن الافتراضي للفرع. تمريره
    يجعل بيع مخزن غير الافتراضي ممكنًا من الشاشة والـAPI — الرصيد
    يُقرأ من مخزن الصرف لا من الافتراضي.
    """

    allow_over_limit = serializers.BooleanField(required=False, default=False)
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all(), required=False, allow_null=True)
    location = serializers.PrimaryKeyRelatedField(
        queryset=StorageLocation.objects.all(), required=False, allow_null=True
    )


class SalesOrderConvertLineSerializer(serializers.Serializer):
    """كمية بند في تحويل جزئي: معرّف بند الأمر وكمية موجبة."""

    line = serializers.IntegerField(min_value=1)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.001"))


class SalesOrderConvertSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تحويل أمر بيع إلى فاتورة: تاريخ اختياري، وكميات بنود للتحويل الجزئي.

    بلا lines = فوترة كل المتبقي (السلوك القديم). ومعها تُفوتر الكميات
    المذكورة فقط، والبند غير المذكور يبقى قابلًا للفوترة لاحقًا.
    """

    invoice_date = BlankableDateField()
    lines = SalesOrderConvertLineSerializer(many=True, required=False, allow_null=True)

    def validate_lines(self, value):
        # None = الحقل مُرسل بلا قيمة (أو غائب فلا يُستدعى أصلًا) ⇒ فوترة كل
        # المتبقي. أما [] فهو طلب صريح بلا سطور: كان يسقط إلى «كل المتبقي»
        # فتحوّل ضغطة خاطئة إلى فوترة أمر كامل.
        if value is None:
            return None
        if not value:
            raise serializers.ValidationError(
                "اختر سطرًا واحدًا على الأقل للفوترة — أو احذف الحقل «lines» لفوترة كل المتبقي."
            )
        ids = [row["line"] for row in value]
        duplicated = sorted({line_id for line_id in ids if ids.count(line_id) > 1})
        if duplicated:
            # الرسالة تسمّي الصنف صراحةً: «بند مكرر» وحدها لا تقول أي بند،
            # والمستخدم أمام عشرات البنود فيخمّن.
            from .models import SalesOrderLine

            names = [
                name
                for name in SalesOrderLine.objects.filter(pk__in=duplicated)
                .order_by("pk")
                .values_list("product__name", flat=True)
            ]
            labels = "، ".join(names) if names else "، ".join(str(line_id) for line_id in duplicated)
            raise serializers.ValidationError(
                f"بند مكرر في التحويل: الصنف {labels} مذكور في أكثر من سطر — اجمع كميته في سطر واحد حتى لا تُفوتر مرتين."
            )
        return value


class CustomerAdvanceRecognizeSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إثبات إيراد من دفعة مقدمة: مبلغ موجب وتاريخ إثبات اختياري."""

    def validate_revenue_account_code(self, value):
        if value:
            return value
        from accounting.services import linked_account_code

        company = self.context.get("company") or getattr(self.context.get("request"), "company", None)
        if company is None:
            return "4000"
        return linked_account_code(company, "default_revenue_account", "4000")

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    recognition_date = BlankableDateField()
    # بلا قيمة من العميل: كود حساب الإيراد المربوط في إعدادات المحاسبة
    # (4000 افتراضيًا) — لا الكود المحفور، فشركة بأكواد مختلفة لا ترحّل
    # الاعتراف على حساب غير موجود.
    revenue_account_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    # خدمي ١٠: نسبة ضريبة اختيارية — المبلغ شاملها فيُفصل 2100 عن الإيراد.
    tax_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default="")
    # الفاتورة المستند إليها: بلا ربط يُعترف بإيراد بلا بيع يقابله.
    sales_invoice = serializers.PrimaryKeyRelatedField(
        queryset=SalesInvoice.objects.all(), required=False, allow_null=True
    )


class CustomerAdvanceAllocateSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تخصيص دفعة مقدمة على فاتورة: فاتورة مرحّلة ومبلغ موجب وتاريخ اختياري."""

    invoice = serializers.PrimaryKeyRelatedField(queryset=SalesInvoice.objects.all())
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    allocation_date = BlankableDateField()
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default="")


class CustomerAdvanceAutoAllocationLockSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """قفل/فتح الاستهلاك التلقائي: Boolean صريح لا نص."""

    locked = serializers.BooleanField()


class CustomerAdvanceRefundRequestSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """رد جزئي/كلي من دفعة مقدمة: مبلغ موجب وتاريخ وخزينة اختياريان."""

    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    refund_date = BlankableDateField()
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True, default="")


class OpeningStockReverseSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس افتتاح مخزون: سبب موثّق اختياري بطول محدود، وتاريخ عكس اختياري.

    بلا تاريخ صريح يقع العكس بتاريخ يومه — وهو التاريخ الصحيح دائمًا (لا تاريخ
    الافتتاح القديم الذي قد يكون في فترة مقفلة). التاريخ الصريح يُمرَّر حين
    يحتاج المستخدم عكسًا داخل فترة مفتوحة بعينها.
    """

    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    entry_date = serializers.DateField(required=False, allow_null=True)


class PosItemSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """بند سلة نقطة البيع: الصنف والكمية والخصم فقط (السعر من الكتالوج).

    التشغيلة والسيريالات تصلان من الشاشة كرقم/قائمة ويحلهما المستودع
    داخل الخدمة (company، branch، product) — بلا تصريحهما هنا كان
    المسلسل يرفضهما كحقلين مجهولين فيفشل بيع أي صنف متتبع.
    """

    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.all(),
        error_messages={
            # الشاشة عربية: رسالة DRF الإنجليزية على صنف غلط في وش الكاشير
            # عيب واجهة. الرسالة هنا فقط، والـqueryset كما هو.
            "does_not_exist": "الصنف بالمعرف «{pk_value}» غير موجود في هذه الشركة.",
            "incorrect_type": "معرف الصنف غير صحيح ({data_type}).",
        },
    )
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.001"))
    discount_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    batch = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    serial_numbers = serializers.ListField(
        child=serializers.CharField(max_length=120, allow_blank=True), required=False, allow_null=True
    )


class PosPriceOverrideSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """تعديل سعر معتمد لصنف في السلة (يحتاج صلاحية الاعتماد في الخدمة)."""

    product = serializers.IntegerField(min_value=1)
    unit_price = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    tax_rate = serializers.DecimalField(
        max_digits=6, decimal_places=3, min_value=Decimal("0"), required=False, allow_null=True
    )


class PosPaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """سطر دفع مختلط: طريقة الدفع وحساب الخزينة والمبلغ.

    الطريقة مقيدة بطريقتي الدفعة الفعليتين في `SalesPayment.Method` — كانت
    نصًا حرًا فيُخزَّن أي نص في `SalesPayment.method` بلا فحص (M-040).
    والحساب مطلوب: سطر بلا حساب كان يمر من المسلسل ثم يسقط في الخدمة
    (500) أو يُكتب بلا خزينة.
    """

    method = serializers.ChoiceField(
        choices=SalesPayment.Method.choices,
        error_messages={
            "invalid_choice": "طريقة الدفعة غير معروفة — نقدي (CASH) أو بنكي (BANK).",
            "required": "سطر الدفعة يحتاج طريقة صريحة: نقدي (CASH) أو بنكي (BANK).",
        },
    )
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(),
        error_messages={
            "required": "سطر الدفعة يحتاج حساب خزينة (نقدي أو بنكي).",
            "null": "سطر الدفعة يحتاج حساب خزينة (نقدي أو بنكي).",
            "does_not_exist": "حساب الخزينة غير موجود في شركتك.",
        },
    )
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))


class PosSaleSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """بيع سريع: الحمولة تُفحص كمسلسل قبل الخدمة.

    كان الـView يقرأ `request.data` مباشرة: بنود السلة تُمرَّر كما وردت
    (كمية نصية أو سالبة تصل إلى الخدمة)، والدفعات كذلك، والحقول المجهولة
    تُسقَط بصمت.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all())
    payment_method = serializers.ChoiceField(
        choices=SalesInvoice.PaymentMethod.choices, required=False, default=SalesInvoice.PaymentMethod.CASH
    )
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all(), required=False, allow_null=True)
    items = PosItemSerializer(many=True)
    payments = PosPaymentSerializer(many=True, required=False, allow_null=True)
    # مخزن/موقع الصرف: المفقود يُحلّ إلى الافتراضي — والمحدد يجعل بيع
    # نقطة البيع من مخزن غير الافتراضي ممكنًا.
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all(), required=False, allow_null=True)
    location = serializers.PrimaryKeyRelatedField(
        queryset=StorageLocation.objects.all(), required=False, allow_null=True
    )
    invoice_discount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    price_overrides = PosPriceOverrideSerializer(many=True, required=False, allow_null=True)
    # مخزن/موقع الصرف: اختياريان، والافتراضي للفرع عند الغياب.
    warehouse = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    location = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    # سبب مكتوب لأي تعديل سعر/ضريبة أو خصم — إلزامي في الخدمة ويُسجَّل في
    # سجل التدقيق (LM-001). وجوده هنا يمنع إسقاطه بصمت من الحمولة.
    override_reason = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=500)

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("لا توجد أصناف للبيع.")
        return value

    def validate(self, attrs):
        """حارس الدفعات المختلطة: النوع والحساب والتناسق مع طريقة الفاتورة (M-040).

        كانت الدفعات تُقبل في أي حالة: سطر بطريقة مجهولة يُخزَّن كما هو،
        وسطر بلا حساب يسقط في الخدمة (500)، وMIXED بلا سطور يمرّ فتخرج
        فاتورة مختلطة بلا دفعة، وحساب مكرر يفتح سطرين على الخزينة نفسها.
        شاشة البيع ترسل سطر الدفعة مع النقدي/البنكي أيضًا (والخدمة تعيد
        بناء دفعة النقد/البنك عند الترحيل)، فلا نرفضه — لكن لا نمرّره وهو
        يخالف طريقة دفع الفاتورة أو حساب خزينتها.
        """
        payments = attrs.get("payments") or []
        method = attrs.get("payment_method") or SalesInvoice.PaymentMethod.CASH
        if method == SalesInvoice.PaymentMethod.MIXED and not payments:
            raise serializers.ValidationError({"payments": "الدفع المختلط يحتاج سطر دفعة واحدًا على الأقل (نقدي/بنكي)."})
        invoice_account = attrs.get("treasury_account")
        invoice_account_id = getattr(invoice_account, "pk", invoice_account)
        # حساب الفاتورة نفسه يتبع نوعها: نقدي على صندوق، بنكي على بنك.
        # في المختلط الحساب على مستوى الفاتورة غائب عادةً (كل سطر بحسابه).
        invoice_error = payment_method_account_error(method, invoice_account)
        if invoice_error is not None:
            # تحت المفتاحين معًا: الشاشة تقرأ payments، ورسالة الحقل تبقى
            # في موضعها لحساب الفاتورة نفسه.
            raise serializers.ValidationError({"treasury_account": invoice_error, "payments": [invoice_error]})
        seen_accounts = set()
        for row in payments:
            account = row.get("treasury_account")
            account_id = getattr(account, "pk", account)
            if account_id in seen_accounts:
                raise serializers.ValidationError(
                    {"payments": "حساب خزينة مكرر في الدفعات — اجمع المبلغ في سطر واحد لكل حساب."}
                )
            seen_accounts.add(account_id)
            if method != SalesInvoice.PaymentMethod.MIXED:
                if row.get("method") != method:
                    raise serializers.ValidationError({"payments": "طريقة سطر الدفعة تخالف طريقة دفع الفاتورة."})
                if invoice_account_id is not None and account_id != invoice_account_id:
                    raise serializers.ValidationError({"payments": "حساب سطر الدفعة يخالف حساب خزينة الفاتورة."})
            # نوع الحساب يتبع طريقة السطر — في المختلط كذلك: سطر نقدي على
            # حساب بنكي (أو العكس) كان يمر من المسلسل ثم يُقيَّد بنكًا بينما
            # النقد يدخل الدرج، فيظهر الفرق في مطابقة الإغلاق.
            kind_error = payment_method_account_error(row.get("method"), account)
            if kind_error is not None:
                raise serializers.ValidationError({"payments": kind_error})
        return attrs


class PosPreviewSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إجماليات السلة قبل البيع.

    شاشة البيع ترسل نفس جسم البيع (branch، payment_method، treasury_account)
    إلى المعاينة أيضًا — هذه الحقول مقبولة هنا وتُهمَل لأن المعاينة لا تكتب
    شيئًا ولا تفتح جلسة؛ رفضها كان يكسر شاشة البيع.
    """

    company = serializers.PrimaryKeyRelatedField(read_only=True)
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all(), required=False, allow_null=True)
    payment_method = serializers.CharField(max_length=20, required=False, allow_blank=True)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all(), required=False, allow_null=True)
    items = PosItemSerializer(many=True)
    invoice_discount = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal("0"), required=False, default=Decimal("0")
    )
    price_overrides = PosPriceOverrideSerializer(many=True, required=False, allow_null=True)
    # شاشة البيع ترسل مخزن/موقع الصرف للبيع والمعاينة معًا؛ المعاينة لا
    # تكتب شيئًا فتقبلهما وتهملهما — رفضهما كان يكسر الشاشة.
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all(), required=False, allow_null=True)
    location = serializers.PrimaryKeyRelatedField(
        queryset=StorageLocation.objects.all(), required=False, allow_null=True
    )

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("لا توجد أصناف.")
        return value


class PosSessionCloseSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إغلاق وردية: النقدية المعدودة رقم غير سالب."""

    counted_cash = serializers.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0"))


class StockTransferShipSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """شحن تحويل مخزون: تاريخ الشحن اختياري ويقبل ""."""

    shipped_date = BlankableDateField()


class StockTransferReverseSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس تحويل مخزون: سبب العكس إلزامي — العكس حدث تدقيقي مفسَّر."""

    reason = serializers.CharField(max_length=255, allow_blank=False)


class StockTransferReceiveLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """سطر استلام: بند التحويل والكمية المستلمة (وسيريالاتها إن وُجدت)."""

    transfer_line = serializers.IntegerField(min_value=1)
    quantity_received = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0"))
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=100), required=False)


class StockTransferReceiveSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """استلام تحويل مخزون: كميات الوجهة وتاريخ الاستلام ومن استلم."""

    receipt_date = BlankableDateField()
    received_by_name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    close_transfer = serializers.BooleanField(required=False, default=False)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    lines = StockTransferReceiveLineSerializer(many=True)


class StockTransferPostSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """ترحيل تحويل مخزون: مخزن المصدر والوجهة اختياريان (الافتراضي للفرع)."""

    from_warehouse = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    to_warehouse = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class StockAdjustmentPostSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """ترحيل تسوية مخزون: المخزن والموقع اختياريان وتُتحقق منهما الخدمة."""

    warehouse = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    location = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class StockAdjustmentReverseSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """عكس تسوية مرحّلة: سبب إلزامي يُسجَّل في سجل التدقيق."""

    reason = serializers.CharField(max_length=255)


class StockCountAddLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """بند جلسة جرد: المنتج والكمية المعدودة والتشغيلة إن لزمت."""

    product = serializers.IntegerField(min_value=1)
    batch = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    counted_quantity = serializers.DecimalField(
        max_digits=14, decimal_places=3, min_value=Decimal("0"), required=False, allow_null=True
    )


class StockCountEntrySerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """سطر إدخال عدّ: معرّف السطر والكمية المعدودة."""

    line_id = serializers.IntegerField(min_value=1)
    counted_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0"))


class StockCountSubmitSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """إدخال كميات العدّ الأعمى ثم نقل الجلسة للمراجعة."""

    counts = StockCountEntrySerializer(many=True)


class StockCountApproveSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """اعتماد جلسة جرد: سبب مكتوب اختياري."""

    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class SalesmanCommissionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """نسبة عمولة مندوب + رصيده المستحق (ه٢)."""

    salesman_name = serializers.CharField(source="salesman.get_full_name", read_only=True)
    outstanding = serializers.SerializerMethodField()

    class Meta:
        model = SalesmanCommission
        fields = ["id", "company", "salesman", "salesman_name", "rate", "is_active", "outstanding"]

    def get_outstanding(self, obj):
        from .services import salesman_commission_outstanding

        return str(salesman_commission_outstanding(obj.company, obj.salesman))


class SalesmanCommissionSettlementSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """سداد عمولة مندوب (ه٢) — يُرحّل عند الإنشاء عبر الخزينة."""

    salesman_name = serializers.CharField(source="salesman.get_full_name", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = SalesmanCommissionSettlement
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "salesman",
            "salesman_name",
            "number",
            "settlement_date",
            "treasury_account",
            "treasury_account_name",
            "amount",
            "status",
            "notes",
            "journal_entry",
        ]
        read_only_fields = ["number", "status", "journal_entry"]
