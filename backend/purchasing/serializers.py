"""مسلسلات المشتريات."""

from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin, DocumentNumberField, NonNegativeLineMixin
from core.numbering import manual_number_error, manual_number_problem, number_in_use

from core.permissions import default_branch_for_create, write_branch_from_request
from core.validation import line_tax_rate_error
from permissions.services import user_has_permission_in_request

from .models import (
    BranchPurchasePolicy,
    GoodsReceiptLine,
    GoodsReceiptNote,
    PaymentAllocation,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierAdvance,
    SupplierExchange,
    SupplierExchangeLine,
    SupplierPayment,
    SupplierQuote,
    SupplierQuoteLine,
    SupplierRFQ,
    SupplierRFQLine,
)
from .services import assert_rfq_in_branch, purchase_invoice_payment_for
from retail.uom import resolve_line_unit
from core.clock import today as clock_today

# القرش: نفس وحدة تقريب القيد (retail.costing.CENT) — قيمة الإذن لازم تطابقه.
CENT = Decimal("0.01")


def _purchase_price_from_list(company, supplier, price_list, product, on_date, quantity=None):
    """سعر بند أمر شراء من قائمة أسعار الشراء (صريحة → قائمة
    المورّد → الافتراضية)، وإلا سعر شراء المنتج.

    quantity: كمية البند — بها تُطبَّق شريحة الكمية الصحيحة (A12)؛
    بلا تمريرها كان أمر بكمية 10 يأخذ سعر شريحة الوحدة.
    """
    from price_lists.services import resolve_price

    price = resolve_price(
        company=company,
        kind="PURCHASE",
        product=product,
        price_list=price_list,
        partner=supplier,
        on_date=on_date,
        quantity=quantity if quantity is not None else Decimal("1"),
    )
    return price if price is not None else product.purchase_price


def _check_purchase_policy(company, branch, supplier):
    """سياسة شراء الفرع عند إنشاء/تعديل مستند شراء — رفض عربي واضح."""
    from .services import check_branch_purchase_policy

    try:
        check_branch_purchase_policy(company, branch, supplier)
    except ValueError as exc:
        raise serializers.ValidationError(str(exc)) from exc


class DocumentNumberMixin:
    """رقم المستند في الواجهة: الرقم الفعلي، وللمسودة «مسودة #<المعرّف>»."""

    def get_number(self, obj) -> str:
        from core.numbering import display_number

        return display_number(obj)


class PurchaseOrderLineSerializer(NonNegativeLineMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    # وحدة الإدخال ومعاملها — يُحسب المعامل في الخادم ويُحفظ لقطةً على السطر.
    unit_name = serializers.CharField(source="unit.name", read_only=True)
    # الوحدة الأساسية للصنف: شاشة إذن الاستلام تعرض بها المتبقي وتستلم بها.
    base_unit = serializers.IntegerField(source="product.base_unit_id", read_only=True)
    base_unit_name = serializers.CharField(source="product.base_unit.name", read_only=True)
    # المتبقي للفوترة = كمية الأمر − المفوتر، لا − المستلم: بضاعة
    # استُلمت بإذن ولم تُفوتر بعد كان «كمية − مستلم» صفرًا فلا تُفوتر
    # أبدًا (بند ٣/٤). تُحسب من بنود فواتير الشراء المرحّلة المرتبطة بالبند.
    invoiced_quantity = serializers.SerializerMethodField()
    uninvoiced_quantity = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrderLine
        fields = [
            "id",
            "product",
            "product_name",
            "quantity",
            "unit",
            "unit_name",
            "base_unit",
            "base_unit_name",
            "unit_factor",
            "received_quantity",
            "invoiced_quantity",
            "uninvoiced_quantity",
            "unit_cost",
            "tax_rate",
            "line_total",
        ]
        read_only_fields = [
            "received_quantity",
            "invoiced_quantity",
            "uninvoiced_quantity",
            "unit_factor",
            "line_total",
        ]
        # التكلفة اختيارية: تُحلّ من قائمة أسعار الشراء عند الإنشاء.
        extra_kwargs = {"unit_cost": {"required": False}}

    def validate(self, attrs):
        """الوحدة تُتحقق مرة واحدة هنا: وحدة غير معرَّفة على الصنف تُرفض
        برسالة عربية، والمعامل يُحسب في الخادم لا يُقبل من الواجهة."""
        attrs = super().validate(attrs)
        product = attrs.get("product", getattr(self.instance, "product", None))
        unit = attrs.get("unit", getattr(self.instance, "unit", None))
        if product is not None:
            try:
                unit_obj, factor = resolve_line_unit(product, unit)
            except ValueError as exc:
                raise serializers.ValidationError({"unit": str(exc)}) from None
            if unit_obj is not None:
                attrs["unit_factor"] = factor
        return attrs

    @staticmethod
    def _invoiced_base(obj):
        """المفوتر تراكميًا **بالوحدة الأساسية** من فواتير الشراء المرحّلة.

        بنود الفواتير قد تكون بوحدات مختلفة (كرتونة/قطعة)، فالجمع يكون على
        `base_quantity()` ثم يُردّ لوحدة البند — جمع الكميات الخام كان يخلط
        الوحدات فيظهر المفوتر ١٢٠ على أمر بـ١٠ كراتين.
        """
        annotated = getattr(obj, "invoiced_total", None)
        if annotated is not None:
            return Decimal(annotated)
        # invoice_lines محمّلة مسبقًا في شاشة الأوامر (Prefetch)، وإلا
        # استعلام واحد لهذا البند.
        return sum(
            (
                line.base_quantity()
                for line in obj.invoice_lines.all()
                if line.invoice.status == PurchaseInvoice.Status.POSTED
            ),
            Decimal("0"),
        )

    def get_invoiced_quantity(self, obj):
        return obj.to_order_unit(self._invoiced_base(obj))

    def get_uninvoiced_quantity(self, obj):
        return Decimal(obj.quantity) - self.get_invoiced_quantity(obj)


class PurchaseOrderSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = PurchaseOrderLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = PurchaseOrder
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "supplier",
            "supplier_name",
            "number",
            "order_date",
            "status",
            "subtotal",
            "tax_total",
            "total",
            "notes",
            "lines",
            "created_at",
            "price_list",
            "rfq",
        ]
        read_only_fields = ["company", "number", "status", "subtotal", "tax_total", "total", "created_at", "rfq"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def create(self, validated_data):
        from .services import compute_totals

        _check_purchase_policy(validated_data["company"], validated_data.get("branch"), validated_data.get("supplier"))
        lines_data = validated_data.pop("lines")
        order = PurchaseOrder.objects.create(**validated_data)
        lines = []
        for d in lines_data:
            product = d["product"]
            if d.get("unit_cost") is None:
                d["unit_cost"] = _purchase_price_from_list(
                    order.company,
                    order.supplier,
                    order.price_list,
                    product,
                    order.order_date,
                    quantity=d.get("quantity"),
                )
            line = PurchaseOrderLine(order=order, **d)
            line.save()
            lines.append(line)
        totals = compute_totals(lines)
        order.subtotal = totals["subtotal"]
        order.tax_total = totals["tax_total"]
        order.total = totals["total"]
        order.save(update_fields=["subtotal", "tax_total", "total"])
        return order

    def update(self, instance, validated_data):
        if instance.status != PurchaseOrder.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل أمر شراء بعد اعتماده.")
        _check_purchase_policy(
            instance.company,
            validated_data.get("branch", instance.branch),
            validated_data.get("supplier", instance.supplier),
        )
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            lines = []
            for d in lines_data:
                product = d["product"]
                if d.get("unit_cost") is None:
                    d["unit_cost"] = _purchase_price_from_list(
                        instance.company,
                        instance.supplier,
                        instance.price_list,
                        product,
                        instance.order_date,
                        quantity=d.get("quantity"),
                    )
                line = PurchaseOrderLine(order=instance, **d)
                line.save()
                lines.append(line)
        from .services import compute_totals

        totals = compute_totals(instance.lines.all())
        instance.subtotal = totals["subtotal"]
        instance.tax_total = totals["tax_total"]
        instance.total = totals["total"]
        instance.save()
        return instance


class PurchaseInvoiceLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند أمر الشراء وبند الاستلام كانا مُقيَّدين هنا صراحةً
    # (validate_purchase_order_line / validate_goods_receipt_line) — تحقّقت
    # المراجعة أن القيد قائم فعليًا، فلم يُضَف لهما company_lookups.

    product_name = serializers.CharField(source="product.name", read_only=True)
    tax_code_name = serializers.CharField(source="tax_code.name", read_only=True)
    # وحدة الإدخال ومعاملها (يُحسب في الخادم ويُحفظ لقطةً على السطر).
    unit_name = serializers.CharField(source="unit.name", read_only=True)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal("0.0001"))
    # التكلفة اختيارية كأمر الشراء تمامًا: تُحلّ من قائمة أسعار الشراء
    # (الصريحة → قائمة المورّد → الافتراضية) ثم سعر شراء المنتج. إلزامها
    # هنا كان يرفض 400 «unit_cost مطلوب» لبند سعّره أمر الشراء نفسه.
    unit_cost = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False)

    class Meta:
        model = PurchaseInvoiceLine
        fields = [
            "id",
            "product",
            "product_name",
            "purchase_order_line",
            "goods_receipt_line",
            "quantity",
            "unit",
            "unit_name",
            "unit_factor",
            "unit_cost",
            "discount_amount",
            "tax_rate",
            "tax_code",
            "tax_code_name",
            "line_total",
            "batch_number",
            "expiry_date",
            "serial_numbers",
        ]
        read_only_fields = ["line_total", "unit_factor"]

    def validate_purchase_order_line(self, pol):
        company = self._company()
        if pol is not None and company is not None and pol.order.company_id != company.pk:
            raise serializers.ValidationError("بند أمر الشراء لا يتبع شركة المستند.")
        return pol

    def validate_goods_receipt_line(self, grl):
        company = self._company()
        if grl is not None and company is not None and grl.goods_receipt.company_id != company.pk:
            raise serializers.ValidationError("بند إذن الاستلام لا يتبع شركة المستند.")
        return grl

    def to_internal_value(self, data):
        data = dict(data) if hasattr(data, "keys") else data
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
        """نسبة ضريبة البند: لا سالبة وبسقف 100% — وقت الحفظ لا عند الترحيل.

        نسبة سالبة كانت تُقبل وتُرحّل الإجمالي ناقصًا، فيسقط سطر الضريبة
        من القيد ويُرفض الترحيل بـ«قيد غير متوازن» برسالة لا تشير للسبب.
        """
        error = line_tax_rate_error(attrs.get("tax_rate"))
        if error:
            raise serializers.ValidationError({"tax_rate": error})
        # خصم البند: لا سالب ولا أكبر من قيمة البند — قيمة سالبة كانت
        # تمرّ إلى compute_totals ثم إلى الطبقة والقيد.
        discount = attrs.get("discount_amount", getattr(self.instance, "discount_amount", Decimal("0")))
        if discount is not None and Decimal(str(discount)) < 0:
            raise serializers.ValidationError({"discount_amount": "خصم البند لا يكون سالبًا."})
        quantity = attrs.get("quantity", getattr(self.instance, "quantity", None))
        unit_cost = attrs.get("unit_cost", getattr(self.instance, "unit_cost", None))
        if discount and quantity is not None and unit_cost is not None:
            gross = (Decimal(str(quantity)) * Decimal(str(unit_cost))).quantize(Decimal("0.01"))
            if Decimal(str(discount)) > gross:
                raise serializers.ValidationError(
                    {"discount_amount": f"خصم البند ({discount}) أكبر من قيمة البند ({gross})."}
                )
        # وحدة السطر ومعاملها من وحدات الصنف نفسها — لا رقم من الواجهة.
        if "unit" in attrs or self.instance is None:
            product = attrs.get("product", getattr(self.instance, "product", None))
            try:
                unit_obj, factor = resolve_line_unit(product, attrs.get("unit"))
            except ValueError as exc:
                raise serializers.ValidationError({"unit": str(exc)}) from exc
            attrs["unit"] = unit_obj
        return attrs


def _line_duplicate_signature(line):
    """مفتاح تكرار بند فاتورة الشراء.

    المقارنة على: المنتج، والتشغيلة (للمنتج المتتبع بالتشغيلة فقط)، وسعر
    الوحدة، ونسبة الضريبة، وخصم البند. الكمية مستبعدة عمدًا: سطران
    متطابقان بكميتين مختلفتين تكرار يُرفض. الوحدة صفة على المنتج، فلا
    مقارنة عليها. الخصم داخل المقارنة: سطران بنفس السعر وخصمين مختلفين
    ليسا تكرارًا — جمعهما كان يمحو أحد الخصمين.
    """
    product = line.get("product")
    batch = ""
    if getattr(product, "tracking_mode", None) == "BATCH":
        batch = (line.get("batch_number") or "").strip()
    unit = line.get("unit")
    return (
        getattr(product, "pk", product),
        getattr(unit, "pk", unit),
        Decimal(str(line.get("unit_cost") or 0)),
        Decimal(str(line.get("discount_amount") or 0)),
        Decimal(str(line.get("tax_rate") or 0)),
        batch,
    )


class PurchaseInvoiceSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # خانة الرقم: تُقرأ معروضةً وتُكتب يدويًا (رقم يكتبه المستخدم بنفسه،
    # بصلاحية الترحيل، ويُفحص تكراره عند الترحيل).
    number = DocumentNumberField()
    lines = PurchaseInvoiceLineSerializer(
        many=True, allow_empty=False, error_messages={"empty": "فاتورة الشراء تحتاج بندًا واحدًا على الأقل."}
    )
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)
    # مرجع مستند العكس — من annotation في القائمة (Subquery واحد للصفحة).
    reversal_entry_number = serializers.SerializerMethodField()
    reversal_entry_date = serializers.SerializerMethodField()
    # حالة السداد — محسوبة للعرض فقط (تخصيص مدفوعات المورّد FIFO)؛
    # انظر purchasing/services.py::purchase_invoice_payment_map.
    goods_receipt_number = serializers.CharField(source="goods_receipt.number", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    payment_status = serializers.SerializerMethodField()
    # شيك صادر مربوط بالفاتورة ولم يُحصَّل — للعرض فقط، من نفس خريطة السداد.
    pending_cheque_amount = serializers.SerializerMethodField()
    pending_cheques = serializers.SerializerMethodField()
    paid_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()
    excess_amount = serializers.SerializerMethodField()

    def validate_wht_rate(self, value):
        """نسبة خصم المنبع 0–100 برسالة على الحقل نفسه.

        بلا الفحص: −٣٪ تُرحّل صفرًا بصمت و١٥٠٪ تُرجع خطأ قيد غير متوازن
        لا يدل على السبب. القاعدة نفسها في الموديل وقيد قاعدة البيانات.
        """
        rate = Decimal(str(value or "0"))
        if rate < 0 or rate > 100:
            raise serializers.ValidationError("نسبة خصم المنبع بين 0 و 100.")
        return value

    class Meta:
        model = PurchaseInvoice
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "supplier",
            "supplier_name",
            "purchase_order",
            "goods_receipt",
            "goods_receipt_number",
            "warehouse",
            "warehouse_name",
            "number",
            # رقم فاتورة المورّد — عمود «رقم الفاتورة» في شيت المشتريات.
            "supplier_invoice_number",
            "invoice_date",
            "due_date",
            "status",
            "subtotal",
            "discount_amount",
            "discount_amount_fc",
            "payment_method",
            "treasury_account",
            "tax_total",
            "total",
            "currency",
            "exchange_rate",
            "subtotal_fc",
            "tax_total_fc",
            "total_fc",
            "wht_rate",
            "wht_amount",
            "wht_amount_fc",
            "journal_entry",
            "journal_number",
            "reversal_entry_number",
            "reversal_entry_date",
            "asset",
            "notes",
            "lines",
            "created_at",
            "price_list",
            "payment_status",
            "pending_cheque_amount",
            "pending_cheques",
            "paid_amount",
            "remaining_amount",
            "excess_amount",
        ]
        read_only_fields = [
            "company",
            "status",
            "subtotal",
            "tax_total",
            "total",
            "subtotal_fc",
            "tax_total_fc",
            "total_fc",
            "wht_amount",
            "wht_amount_fc",
            "journal_entry",
            "asset",
            "created_at",
            "payment_status",
            "pending_cheque_amount",
            "pending_cheques",
            "paid_amount",
            "remaining_amount",
            "excess_amount",
        ]

    def _payment(self, obj):
        return purchase_invoice_payment_for(self.context, obj)

    def get_reversal_entry_number(self, obj):
        return getattr(obj, "reversal_entry_number", None) or None

    def get_reversal_entry_date(self, obj):
        value = getattr(obj, "reversal_entry_date", None)
        return value.isoformat() if value else None

    def get_payment_status(self, obj):
        return self._payment(obj)["payment_status"]

    def get_pending_cheque_amount(self, obj):
        return str(self._payment(obj).get("pending_cheque_amount", "0"))

    def get_pending_cheques(self, obj):
        return self._payment(obj).get("pending_cheques", [])

    def get_paid_amount(self, obj):
        return str(self._payment(obj)["paid_amount"])

    def get_remaining_amount(self, obj):
        return str(self._payment(obj)["remaining_amount"])

    def get_excess_amount(self, obj):
        return str(self._payment(obj).get("excess_amount", Decimal("0")))

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        company = attrs.get("company")
        if company is None and self.instance is not None:
            company = self.instance.company
        if company is None:
            from core.permissions import company_from_request

            company = company_from_request(self.context["request"])
        if "number" in attrs and company is not None:
            self._validate_manual_number(attrs, company)
        # مورّد موقوف لا يُشترى منه (بند محتمل من مراجعة 15 ديسمبر).
        supplier_obj = attrs.get("supplier", getattr(self.instance, "supplier", None))
        if supplier_obj is not None and not supplier_obj.is_active:
            raise serializers.ValidationError(
                {"supplier": f"المورّد {supplier_obj.name} موقوف — لا تُسجَّل له فاتورة شراء."}
            )
        # شراء نقدي: خزينة الدفع من شركة الفاتورة وفرعها، ولا تُغيّر على
        # فاتورة صادرة من الترحيل (دفعتها قائمة عليها).
        method = attrs.get("payment_method", getattr(self.instance, "payment_method", None))
        treasury_obj = attrs.get("treasury_account", getattr(self.instance, "treasury_account", None))
        if self.instance is not None and self.instance.status != PurchaseInvoice.Status.DRAFT:
            changed = ("payment_method" in attrs and attrs["payment_method"] != self.instance.payment_method) or (
                "treasury_account" in attrs and attrs["treasury_account"] != self.instance.treasury_account
            )
            if changed:
                raise serializers.ValidationError(
                    {"payment_method": "طريقة الدفع والخزينة على فاتورة صادرة من الترحيل لا تُعدَّل — اعكسها وأصدر غيرها."}
                )
        if method == PurchaseInvoice.PaymentMethod.CASH:
            if treasury_obj is None:
                raise serializers.ValidationError({"treasury_account": "الشراء النقدي يحتاج حساب خزينة يُدفع منه."})
            if company is not None and treasury_obj.company_id != company.pk:
                raise serializers.ValidationError({"treasury_account": "حساب الخزينة لا يتبع شركة الفاتورة."})
            branch_obj = attrs.get("branch", getattr(self.instance, "branch", None))
            if branch_obj is not None and treasury_obj.branch_id not in (None, branch_obj.pk):
                raise serializers.ValidationError(
                    {"treasury_account": "حساب الخزينة يتبع فرعًا آخر — اختر خزينة من فرع الفاتورة."}
                )
        elif treasury_obj is not None:
            raise serializers.ValidationError(
                {"treasury_account": "الفاتورة الآجلة لا تحمل خزينة دفع — اجعلها نقدية أو اترك الخزينة فارغة."}
            )
        # مخزن الاستلام (MH-007): من شركة الفاتورة وفرعها، ونشط. الحكم
        # النهائي عند الترحيل (post_purchase_invoice) حتى لا تمر مسودة
        # قديمة بمخزن فُصل عن الفرع بعد حفظها.
        warehouse_obj = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        if warehouse_obj is not None:
            branch_obj = attrs.get("branch", getattr(self.instance, "branch", None))
            if company is not None and warehouse_obj.company_id != company.pk:
                raise serializers.ValidationError({"warehouse": "مخزن الاستلام لا يتبع شركة الفاتورة."})
            if branch_obj is not None and warehouse_obj.branch_id != branch_obj.pk:
                raise serializers.ValidationError({"warehouse": "مخزن الاستلام لا يتبع فرع الفاتورة."})
            if not warehouse_obj.is_active:
                raise serializers.ValidationError({"warehouse": "مخزن الاستلام غير نشط."})
            grn_obj = attrs.get("goods_receipt", getattr(self.instance, "goods_receipt", None))
            if grn_obj is not None and grn_obj.warehouse_id != warehouse_obj.pk:
                raise serializers.ValidationError(
                    {"warehouse": "مخزن الاستلام لا يطابق مخزن إذن الاستلام المرتبط بالفاتورة."}
                )
        if company is not None:
            invoice_date = attrs.get("invoice_date")
            if invoice_date is None and self.instance is not None:
                invoice_date = self.instance.invoice_date
            if invoice_date is None:
                invoice_date = clock_today()
            for line in attrs.get("lines", []):
                # PP-02: بنود الأمر/الإذن لا تحمل company مباشرة
                # فيتخطاها تضييق الحقول المرجعية — تُفحص عبر رأسها.
                pol = line.get("purchase_order_line")
                if pol is not None and pol.order.company_id != company.pk:
                    raise serializers.ValidationError("بند أمر الشراء لا يتبع شركة المستند.")
                grl = line.get("goods_receipt_line")
                if grl is not None and grl.goods_receipt.company_id != company.pk:
                    raise serializers.ValidationError("بند إذن الاستلام لا يتبع شركة المستند.")
                tax_code = line.get("tax_code")
                if tax_code is not None:
                    if tax_code.company_id != company.pk:
                        raise serializers.ValidationError("الكود الضريبي لا ينتمي إلى هذه الشركة.")
                    error = tax_code.effectiveness_error(invoice_date)
                    if error:
                        raise serializers.ValidationError(error)
        seen_lines = {}
        for index, line in enumerate(attrs.get("lines") or [], start=1):
            signature = _line_duplicate_signature(line)
            first = seen_lines.get(signature)
            if first is not None:
                raise serializers.ValidationError(
                    f"السطر {index} يكرر السطر {first}: نفس المنتج والتشغيلة وسعر الوحدة "
                    "ونسبة الضريبة. اجمع الكميتين في سطر واحد، أو غيّر التشغيلة أو السعر."
                )
            seen_lines[signature] = index
        return attrs

    def _validate_manual_number(self, attrs, company):
        """رقم فاتورة الشراء اليدوي: بصلاحية الترحيل، وعلى مسودة، وبلا تكرار.

        الكتابة اليدوية ليست صلاحية جديدة: من يملك ترحيل فواتير الشراء يكتب
        الرقم، وغيره تُرفض كتابته برسالة صريحة. الفحص هنا مبكر، والحكم النهائي
        في claim_manual_number عند الترحيل.
        """
        manual = (attrs.get("number") or "").strip()
        attrs["number"] = manual
        if not manual:
            return
        request = self.context.get("request")
        if not user_has_permission_in_request(request, company, "purchasing", "post"):
            raise serializers.ValidationError(
                {"number": "كتابة رقم فاتورة الشراء يدويًا تحتاج صلاحية ترحيل فواتير الشراء."}
            )
        if self.instance is not None and self.instance.status != PurchaseInvoice.Status.DRAFT:
            raise serializers.ValidationError(
                {"number": "رقم فاتورة شراء صادرة من الترحيل لا يُعدَّل — اعكسها وأصدر غيرها."}
            )
        problem = manual_number_problem("PI", manual, "فاتورة الشراء")
        if problem is not None:
            raise serializers.ValidationError({"number": problem})
        if number_in_use(PurchaseInvoice, company.pk, manual, exclude_pk=getattr(self.instance, "pk", None)):
            raise serializers.ValidationError({"number": manual_number_error("فاتورة الشراء", manual)})

    def validate_discount_amount(self, value):
        if value is not None and Decimal(str(value)) < 0:
            raise serializers.ValidationError("خصم المورّد لا يكون سالبًا.")
        return value

    def create(self, validated_data):
        _check_purchase_policy(validated_data["company"], validated_data.get("branch"), validated_data.get("supplier"))
        lines_data = validated_data.pop("lines")
        # تاريخ الاستحقاق من شرط سداد المورّد إن لم يُرسل صراحةً.
        if not validated_data.get("due_date"):
            from partners.services import due_date_for

            validated_data["due_date"] = due_date_for(
                validated_data.get("supplier"), validated_data.get("invoice_date")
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
        invoice = PurchaseInvoice.objects.create(**validated_data)
        # بند بلا تكلفة: السعر من قائمة أسعار الشراء كأمر الشراء — بنفس
        # الترتيب (قائمة الفاتورة → قائمة المورّد → الافتراضية → سعر
        # المنتج) وبنفس شريحة الكمية.
        for d in lines_data:
            if d.get("unit_cost") is None:
                d["unit_cost"] = _purchase_price_from_list(
                    invoice.company,
                    invoice.supplier,
                    invoice.price_list,
                    d["product"],
                    invoice.invoice_date,
                    quantity=d.get("quantity"),
                )
        lines = [PurchaseInvoiceLine(invoice=invoice, **d) for d in lines_data]
        for line in lines:
            line.save()
        from .services import apply_invoice_currency_totals

        try:
            apply_invoice_currency_totals(invoice)
        except ValueError as exc:
            raise serializers.ValidationError({"discount_amount": str(exc)})
        invoice.save(
            update_fields=[
                "subtotal",
                "discount_amount",
                "discount_amount_fc",
                "tax_total",
                "total",
                "subtotal_fc",
                "tax_total_fc",
                "total_fc",
                "wht_amount",
                "wht_amount_fc",
            ]
        )
        return invoice

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = PurchaseInvoice.objects.select_for_update().get(pk=instance.pk)
        if instance.status != PurchaseInvoice.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل فاتورة شراء بعد ترحيلها.")
        _check_purchase_policy(
            instance.company,
            validated_data.get("branch", instance.branch),
            validated_data.get("supplier", instance.supplier),
        )
        lines_data = validated_data.pop("lines", None)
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
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            for d in lines_data:
                if d.get("unit_cost") is None:
                    d["unit_cost"] = _purchase_price_from_list(
                        instance.company,
                        instance.supplier,
                        instance.price_list,
                        d["product"],
                        instance.invoice_date,
                        quantity=d.get("quantity"),
                    )
            lines = [PurchaseInvoiceLine(invoice=instance, **d) for d in lines_data]
            for line in lines:
                line.save()
        from .services import apply_invoice_currency_totals

        try:
            apply_invoice_currency_totals(instance)
        except ValueError as exc:
            raise serializers.ValidationError({"discount_amount": str(exc)})
        instance.save()
        return instance


class PurchaseInvoiceDetailSerializer(PurchaseInvoiceSerializer):
    """فاتورة الشراء بصفحة التفاصيل: بماذا سُدِّدت (شيك صادر / دفعة مورّد).

    allocations سطر لكل سداد فعّال برقمه وتاريخه ومبلغه — الشاشة تعرضه
    كرابط، والمتبقي هو الفرق عن إجمالي الفاتورة.
    """

    allocations = serializers.SerializerMethodField()

    class Meta(PurchaseInvoiceSerializer.Meta):
        fields = [*PurchaseInvoiceSerializer.Meta.fields, "allocations"]

    def get_allocations(self, obj):
        from .services import purchase_invoice_settlements

        return purchase_invoice_settlements(obj)


class PurchaseReturnLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند فاتورة الشراء: يُقيَّد بشركة المرتجع عبر فاتورته (SEC-03).
    company_lookups = {"invoice_line": "invoice"}

    product_name = serializers.CharField(source="product.name", read_only=True)
    unit_name = serializers.CharField(source="unit.name", read_only=True)

    class Meta:
        model = PurchaseReturnLine
        fields = [
            "id",
            "product",
            "product_name",
            "invoice_line",
            "quantity",
            "unit",
            "unit_name",
            "unit_factor",
            "unit_cost",
            "tax_rate",
            "line_total",
            "removed_cost",
            "batch",
            "serial_numbers",
        ]
        read_only_fields = ["line_total", "removed_cost", "unit_factor"]

    def validate(self, attrs):
        if "unit" in attrs or self.instance is None:
            product = attrs.get("product", getattr(self.instance, "product", None))
            try:
                unit_obj, factor = resolve_line_unit(product, attrs.get("unit"))
            except ValueError as exc:
                raise serializers.ValidationError({"unit": str(exc)}) from exc
            attrs["unit"] = unit_obj
        return attrs


class PurchaseReturnSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = PurchaseReturnLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)

    class Meta:
        model = PurchaseReturn
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "supplier",
            "supplier_name",
            "purchase_invoice",
            "number",
            "return_date",
            "status",
            "subtotal",
            "tax_total",
            "total",
            "journal_entry",
            "journal_number",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "subtotal",
            "tax_total",
            "total",
            "journal_entry",
            "created_at",
        ]
        extra_kwargs = {"branch": {"required": False}}

    def validate(self, attrs):
        # الفاتورة المرتبطة (رأسًا أو بندًا) تطابق شركة المرتجع
        # وفرعه ومورّده — نفس فحص الخدمة عند الترحيل، مبكرًا هنا.
        from .services import validate_purchase_return_invoice_match

        company = attrs.get("company") or self._company()
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        supplier = attrs.get("supplier", getattr(self.instance, "supplier", None))
        invoice = attrs.get("purchase_invoice", getattr(self.instance, "purchase_invoice", None))
        invoices = [invoice] if invoice is not None else []
        lines = attrs.get("lines")
        if lines is not None:
            invoices += [line["invoice_line"].invoice for line in lines if line.get("invoice_line") is not None]
        elif self.instance is not None:
            invoices += [
                line.invoice_line.invoice
                for line in self.instance.lines.select_related("invoice_line__invoice").all()
                if line.invoice_line_id
            ]
        for linked in invoices:
            try:
                validate_purchase_return_invoice_match(
                    company.pk if company is not None else None,
                    branch.pk if branch is not None else None,
                    supplier.pk if supplier is not None else None,
                    linked,
                )
            except ValueError as exc:
                raise serializers.ValidationError(str(exc)) from exc
        # بند المرتجع المرتبط ببند فاتورة يعكس سعره وضريبته بالضبط (A1) —
        # يُرفض هنا برسالة 400 بدل ترحيل يخفّض الذمة بسعر حر.
        for line in lines or []:
            invoice_line = line.get("invoice_line")
            if invoice_line is None:
                continue
            if "unit_cost" in line and Decimal(str(line["unit_cost"])) != Decimal(str(invoice_line.unit_cost)):
                raise serializers.ValidationError(
                    {
                        "lines": (
                            f"سعر بند المرتجع ({line['unit_cost']}) لا يساوي سعر بند فاتورة الشراء "
                            f"({invoice_line.unit_cost}) — المرتجع يعكس الفاتورة بسعرها."
                        )
                    }
                )
            if "tax_rate" in line and Decimal(str(line["tax_rate"])) != Decimal(str(invoice_line.tax_rate)):
                raise serializers.ValidationError(
                    {
                        "lines": (
                            f"نسبة ضريبة بند المرتجع ({line['tax_rate']}%) لا تساوي نسبة ضريبة بند الفاتورة "
                            f"({invoice_line.tax_rate}%)."
                        )
                    }
                )
        return attrs

    def create(self, validated_data):
        lines_data = validated_data.pop("lines")
        pr = PurchaseReturn.objects.create(**validated_data)
        lines = [PurchaseReturnLine(purchase_return=pr, **d) for d in lines_data]
        for line in lines:
            line.save()
        from .services import compute_totals

        totals = compute_totals(lines)
        pr.subtotal = totals["subtotal"]
        pr.tax_total = totals["tax_total"]
        pr.total = totals["total"]
        pr.save(update_fields=["subtotal", "tax_total", "total"])
        return pr

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = PurchaseReturn.objects.select_for_update().get(pk=instance.pk)
        if instance.status != PurchaseReturn.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل مرتجع بعد ترحيله.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            lines = [PurchaseReturnLine(purchase_return=instance, **d) for d in lines_data]
            for line in lines:
                line.save()
        from .services import compute_totals

        totals = compute_totals(instance.lines.all())
        instance.subtotal = totals["subtotal"]
        instance.tax_total = totals["tax_total"]
        instance.total = totals["total"]
        instance.save()
        return instance


class PaymentAllocationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)

    class Meta:
        model = PaymentAllocation
        fields = ["id", "payment", "invoice", "invoice_number", "amount", "amount_fc", "settled_base"]
        read_only_fields = ["payment"]


class SupplierPaymentSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    # التخصيصات المخزَّنة على فواتير محددة (الحزمة ب) — تُقرأ هنا،
    # وتُكتب كقائمة [{invoice, amount}] عند الإنشاء.
    allocations = PaymentAllocationSerializer(many=True, read_only=True)
    allocations_input = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
    )
    # توزيع يدوي: الباقي غير الموزَّع يبقى على حساب المورّد بدل FIFO تلقائي.
    manual_allocations = serializers.BooleanField(write_only=True, required=False, default=False)
    # مسودة بلا حركة خزينة/قيد حتى يُعتمد طلب الاعتماد المالي عليها،
    # ثم تُرحَّل بإجراء post. غيابه = السلوك القائم (ترحيل فوري).
    draft = serializers.BooleanField(write_only=True, required=False, default=False)
    # قيد الدفعة هو قيد حركة الخزينة التي أنشأتها؛ رقمه للعرض والربط فقط.
    journal_number = serializers.SerializerMethodField()

    class Meta:
        model = SupplierPayment
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "supplier",
            "supplier_name",
            "treasury_account",
            "treasury_name",
            "treasury_transaction",
            "status",
            "reversal_entry",
            "journal_number",
            "number",
            "payment_date",
            "amount",
            "notes",
            "created_at",
            "allocations",
            "allocations_input",
            "manual_allocations",
            "draft",
        ]
        read_only_fields = [
            "company",
            "number",
            "treasury_transaction",
            "status",
            "reversal_entry",
            "journal_number",
            "created_at",
        ]
        extra_kwargs = {"branch": {"required": False}}

    def get_journal_number(self, obj):
        entry = getattr(getattr(obj, "treasury_transaction", None), "journal_entry", None)
        return getattr(entry, "number", None)

    def validate(self, attrs):
        # عزل الفروع: تخصيص الدفعة لا يعبر إلى فاتورة فرع آخر،
        # وإلا اختفى أثره من أعمار ديون فرع الفاتورة. الخدمة تعيد
        # الفحص عند الإنشاء والترحيل حارسًا أخيرًا.
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        allocations = attrs.get("allocations_input")
        invoice_ids = []
        if allocations is not None:
            invoice_ids = [item.get("invoice") or item.get("invoice_id") for item in allocations]
        elif self.instance is not None and "branch" in attrs:
            invoice_ids = list(self.instance.allocations.values_list("invoice_id", flat=True))
        if invoice_ids:
            if branch is None:
                raise serializers.ValidationError({"allocations_input": "حدد فرع الدفعة قبل تخصيصها على فواتير."})
            try:
                invoices = PurchaseInvoice.objects.filter(pk__in=invoice_ids, company=branch.company)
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
                                "فرع فاتورة في التخصيصات لا يطابق فرع الدفعة — لا تُخصَّص دفعة فرع على فاتورة فرع آخر."
                            )
                        }
                    )
        return attrs


# ---------------------------------------------------------------------------
# الحزمة (ب): طلبات عروض أسعار الموردين (RFQ)
# ---------------------------------------------------------------------------


class SupplierRFQLineSerializer(NonNegativeLineMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SupplierRFQLine
        fields = ["id", "rfq", "product", "product_name", "quantity"]
        read_only_fields = ["rfq"]


class SupplierRFQSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = SupplierRFQLineSerializer(many=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    quotes_count = serializers.IntegerField(source="quotes.count", read_only=True)

    class Meta:
        model = SupplierRFQ
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "number",
            "title",
            "rfq_date",
            "needed_by",
            "status",
            "notes",
            "lines",
            "quotes_count",
            "created_at",
        ]
        read_only_fields = ["company", "number", "status", "created_at"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        # العنوان اختياري هنا رغم أن الموديل بلا blank: نموذج الواجهة
        # لا يرسله، وإلزامه يرفض إنشاء الطلبات القائمة (400) بلا مدخل
        # بديل. تاريخ الاحتياج اختياري في الموديل أصلًا.
        extra_kwargs = {
            "branch": {"required": False},
            "title": {"required": False, "allow_blank": True},
        }

    def create(self, validated_data):
        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("الطلب يحتاج بندًا واحدًا على الأقل.")
        rfq = SupplierRFQ.objects.create(**validated_data)
        for d in lines_data:
            SupplierRFQLine.objects.create(rfq=rfq, **d)
        return rfq

    def update(self, instance, validated_data):
        if instance.status != SupplierRFQ.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل طلب عروض بعد إرساله.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            for d in lines_data:
                SupplierRFQLine.objects.create(rfq=instance, **d)
        instance.save()
        return instance


class SupplierQuoteLineSerializer(NonNegativeLineMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند طلب عرض السعر: يُقيَّد بشركة عرض المورد عبر طلبه (SEC-03).
    company_lookups = {"rfq_line": "rfq"}

    rfq_line_product = serializers.CharField(source="rfq_line.product.name", read_only=True)
    line_total = serializers.SerializerMethodField()

    class Meta:
        model = SupplierQuoteLine
        fields = ["id", "quote", "rfq_line", "rfq_line_product", "unit_price", "line_total"]
        read_only_fields = ["quote"]

    def get_line_total(self, obj):
        return str((obj.unit_price * obj.rfq_line.quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class SupplierQuoteSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = SupplierQuoteLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    rfq_number = serializers.CharField(source="rfq.number", read_only=True)
    total = serializers.SerializerMethodField()

    class Meta:
        model = SupplierQuote
        fields = [
            "id",
            "rfq",
            "rfq_number",
            "supplier",
            "supplier_name",
            "status",
            "delivery_days",
            "valid_until",
            "notes",
            "lines",
            "total",
            "created_at",
        ]
        read_only_fields = ["created_at"]

    def get_total(self, obj):
        total = sum((l.unit_price * l.rfq_line.quantity for l in obj.lines.all()), Decimal("0"))
        return str(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    def validate(self, attrs):
        """عزل الفرع على مسار الكتابة: العرض يتبع فرع طلبه، وبنوده بنوده.

        الطلب المرجعي يأتي من جسم الطلب (إنشاء/تعديل) أو من العرض نفسه،
        وبنود العرض لا تخرج عن بنود طلبها — وإلا صار تعديل عرض فرع ربطًا
        بطلب فرع آخر وقراءة لبياناته.
        """
        rfq = attrs.get("rfq") or getattr(self.instance, "rfq", None)
        request = self.context.get("request")
        branch = write_branch_from_request(request) if request is not None else None
        try:
            assert_rfq_in_branch(rfq, branch)
        except ValueError as exc:
            raise serializers.ValidationError({"rfq": str(exc)}) from exc
        for line in attrs.get("lines") or []:
            rfq_line = line.get("rfq_line")
            if rfq_line is not None and rfq is not None and rfq_line.rfq_id != rfq.pk:
                raise serializers.ValidationError(
                    {"lines": "بند العرض يخص طلب عروض آخر — لا يُسعَّر عرض على بنود طلب غيره."}
                )
        return attrs

    def create(self, validated_data):
        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("العرض يحتاج بندًا واحدًا على الأقل.")
        quote = SupplierQuote.objects.create(**validated_data)
        for d in lines_data:
            SupplierQuoteLine.objects.create(quote=quote, **d)
        return quote

    def update(self, instance, validated_data):
        if instance.status not in (SupplierQuote.Status.DRAFT, SupplierQuote.Status.SENT):
            raise serializers.ValidationError("لا يمكن تعديل عرض بهذه الحالة.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            for d in lines_data:
                SupplierQuoteLine.objects.create(quote=instance, **d)
        instance.save()
        return instance


# ---------------------------------------------------------------------------
# إذن استلام بضاعة (GRN) + سياسة شراء الفرع
# ---------------------------------------------------------------------------


class GoodsReceiptLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند أمر الشراء: يُقيَّد بشركة إذن الاستلام عبر أمره (SEC-03).
    company_lookups = {"purchase_order_line": "order"}

    product_name = serializers.CharField(source="product.name", read_only=True)
    uninvoiced_quantity = serializers.DecimalField(max_digits=14, decimal_places=3, read_only=True)
    # وحدة الاستلام: قد تخالف وحدة أمر الشراء (استلام بالقطعة على أمر بالكرتونة).
    unit_name = serializers.CharField(source="unit.name", read_only=True)
    # الوحدة الأساسية وتكلفتها: شاشة الفاتورة تُفوتر المتبقي (بالأساس) بها
    # وبسعرها، فلا تُطبَّق تكلفة وحدة الاستلام على كمية أساسية.
    base_unit = serializers.IntegerField(source="product.base_unit_id", read_only=True)
    base_unit_name = serializers.CharField(source="product.base_unit.name", read_only=True)
    base_unit_cost = serializers.SerializerMethodField()

    def get_base_unit_cost(self, obj):
        return obj.base_unit_cost()

    class Meta:
        model = GoodsReceiptLine
        fields = [
            "id",
            "purchase_order_line",
            "product",
            "product_name",
            "received_quantity",
            "unit",
            "unit_name",
            "unit_factor",
            "unit_cost",
            "base_unit",
            "base_unit_name",
            "base_unit_cost",
            "invoiced_quantity",
            "uninvoiced_quantity",
            "batch_number",
            "expiry_date",
            "serial_numbers",
        ]
        read_only_fields = ["invoiced_quantity", "uninvoiced_quantity", "unit_factor"]
        # المنتج والتكلفة يُشتقان من بند أمر الشراء إن لم يُرسلا.
        extra_kwargs = {"product": {"required": False}, "unit_cost": {"required": False}}

    def validate(self, attrs):
        """الوحدة: تُورَّث من بند أمر الشراء إن لم تُرسل، والمعامل يُحسب هنا."""
        attrs = super().validate(attrs)
        pol = attrs.get("purchase_order_line", getattr(self.instance, "purchase_order_line", None))
        product = attrs.get("product") or (pol.product if pol is not None else getattr(self.instance, "product", None))
        unit = attrs.get("unit", getattr(self.instance, "unit", None))
        if unit is None and pol is not None:
            unit = pol.unit
            if unit is not None:
                attrs["unit"] = unit
        if product is not None:
            try:
                unit_obj, factor = resolve_line_unit(product, unit)
            except ValueError as exc:
                raise serializers.ValidationError({"unit": str(exc)}) from None
            if unit_obj is not None:
                attrs["unit_factor"] = factor
        return attrs


class GoodsReceiptNoteSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = GoodsReceiptLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    purchase_order_number = serializers.CharField(source="purchase_order.number", read_only=True)
    warehouse_name = serializers.SerializerMethodField()
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)
    # قيمة الإذن تُحسب على الخادم مرة واحدة: مجموع (الكمية المستلمة × تكلفة
    # الوحدة) مقرّبًا على القرش. كان المتصفح هو اللى يجمعها، فأى فرق بين
    # تقريب السطر وتقريب الخادم يخلّى العمود يخالف القيد.
    value = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceiptNote
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "supplier",
            "supplier_name",
            "purchase_order",
            "purchase_order_number",
            "warehouse",
            "warehouse_name",
            "number",
            "receipt_date",
            "received_by",
            "received_by_name",
            "status",
            "journal_entry",
            "journal_number",
            "value",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = ["company", "number", "status", "journal_entry", "value", "created_at"]
        extra_kwargs = {"branch": {"required": False}}

    def get_warehouse_name(self, obj):
        return obj.warehouse.name if obj.warehouse_id else ""

    def get_value(self, obj):
        """قيمة الإذن = مجموع قيم السطور، وكل سطر مقرَّب على القرش وحده.

        نفس حساب القيد: `receive_stock` يقرّب (الكمية الأساسية × التكلفة
        الأساسية) لكل سطر ثم يجمع، فبندان ٠٫٢٠١ × ٥٫٠٠ يعطيان ١٫٠١ + ١٫٠١
        = ٢٫٠٢. الجمع قبل التقريب كان يعطي ٢٫٠١ ويخالف القيد بقرش.
        """
        total = Decimal("0")
        for line in obj.lines.all():
            line_value = line.base_quantity() * line.base_unit_cost()
            total += line_value.quantize(CENT, rounding=ROUND_HALF_UP)
        return str(total)

    def validate(self, attrs):
        order = attrs.get("purchase_order", getattr(self.instance, "purchase_order", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        supplier = attrs.get("supplier", getattr(self.instance, "supplier", None))
        if order is not None:
            if branch is not None and order.branch_id != branch.pk:
                raise serializers.ValidationError("فرع إذن الاستلام يختلف عن فرع أمر الشراء.")
            if supplier is not None and order.supplier_id != supplier.pk:
                raise serializers.ValidationError("مورّد إذن الاستلام يختلف عن مورّد أمر الشراء.")
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        if warehouse is not None and branch is not None and warehouse.branch_id != branch.pk:
            raise serializers.ValidationError("مخزن الاستلام لا ينتمي إلى فرع إذن الاستلام.")
        if warehouse is None and branch is not None:
            # بلا مخزن محدد: المخزن الافتراضي للفرع — حتى يظهر عمود
            # المخزن في القائمة ويطابق مكان دخول البضاعة فعليًا.
            from warehouses.models import Warehouse

            default = Warehouse.objects.filter(
                company_id=branch.company_id, branch=branch, is_default=True, is_active=True
            ).first()
            if default is not None:
                attrs["warehouse"] = default
        return attrs

    def _create_lines(self, grn, lines_data):
        for line_data in lines_data:
            pol = line_data["purchase_order_line"]
            line_data.setdefault("product", pol.product)
            if line_data.get("unit_cost") is None:
                # التكلفة الافتراضية تكلفة بند الأمر **بوحدة الاستلام**: أمر
                # بـ١٠٠ للكرتونة يُستلم بالقطعة = ١٠٠ ÷ ١٢ = ٨٫٣٣ للقطعة.
                # أخذ ١٠٠ كما هي على ١٢٠ قطعة كان يقيمة المخزون ١٢٠٠٠ بدل ١٠٠٠.
                unit = line_data.get("unit") or pol.unit
                factor = line_data.get("unit_factor")
                if factor is None:
                    try:
                        _, factor = resolve_line_unit(pol.product, unit)
                    except ValueError:
                        factor = Decimal("1")
                po_factor = pol.resolve_unit_factor() or Decimal("1")
                # تكلفة الأساس بدقة ٦ منازل تُحفظ لقطةً، وسعر وحدة الاستلام
                # للعرض/الطباعة فقط — القيمة تُقرَّب على إجمالي الاستلام.
                base_cost = pol.unit_cost / po_factor
                line_data["base_cost"] = base_cost.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
                line_data["unit_cost"] = (base_cost * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            GoodsReceiptLine.objects.create(goods_receipt=grn, **line_data)

    @transaction.atomic
    def create(self, validated_data):
        lines_data = validated_data.pop("lines")
        if not lines_data:
            raise serializers.ValidationError("إذن الاستلام يحتاج بندًا واحدًا على الأقل.")
        # الرقم يُمنح عند الترحيل لا عند الإنشاء (core.numbering).
        grn = GoodsReceiptNote.objects.create(**validated_data)
        self._create_lines(grn, lines_data)
        return grn

    @transaction.atomic
    def update(self, instance, validated_data):
        # قفل الرأس وإعادة فحص الحالة على النسخة المقفلة: تحديث
        # متزامن مع الترحيل لا يحذف بنود إذن صار مرحّلًا.
        instance = GoodsReceiptNote.objects.select_for_update().get(pk=instance.pk)
        if instance.status != GoodsReceiptNote.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل إذن استلام بعد ترحيله.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if lines_data is not None:
            instance.lines.all().delete()
            self._create_lines(instance, lines_data)
        return instance


class BranchPurchasePolicySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    allowed_supplier_names = serializers.SerializerMethodField()

    class Meta:
        model = BranchPurchasePolicy
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "purchasing_enabled",
            "allowed_suppliers",
            "allowed_supplier_names",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def get_allowed_supplier_names(self, obj):
        return [supplier.name for supplier in obj.allowed_suppliers.all()]


class SupplierAdvanceConsumptionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)

    class Meta:
        model = SupplierAdvance.consumptions.rel.related_model
        fields = ["id", "invoice", "invoice_number", "amount", "consumption_date", "reversed", "created_at"]
        read_only_fields = fields


class SupplierAdvanceSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_account_name = serializers.CharField(source="treasury_account.name", read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    consumptions = SupplierAdvanceConsumptionSerializer(many=True, read_only=True)
    ledger_account_code = serializers.SerializerMethodField()
    ledger_account_name = serializers.SerializerMethodField()
    idempotency_key = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")

    class Meta:
        model = SupplierAdvance
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "supplier",
            "supplier_name",
            "treasury_account",
            "treasury_account_name",
            "ledger_account",
            "ledger_account_code",
            "ledger_account_name",
            "treasury_transaction",
            "number",
            "advance_date",
            "amount",
            "consumed_amount",
            "remaining_amount",
            "status",
            "notes",
            "created_at",
            "consumptions",
            "idempotency_key",
        ]
        read_only_fields = [
            "company",
            "number",
            "treasury_transaction",
            "consumed_amount",
            "status",
            "created_at",
            "consumptions",
        ]

    def get_ledger_account_code(self, obj):
        from .services import SUPPLIER_ADVANCE_CODE

        return obj.ledger_account.code if obj.ledger_account_id else SUPPLIER_ADVANCE_CODE

    def get_ledger_account_name(self, obj):
        return obj.ledger_account.name_ar if obj.ledger_account_id else "دفعات مقدمة للموردين"

    def create(self, validated_data):
        from .services import create_supplier_advance

        company = validated_data.pop("company", None) or self.context["request"].user.company
        return create_supplier_advance(
            company=company,
            branch=validated_data["branch"],
            supplier=validated_data["supplier"],
            treasury_account=validated_data["treasury_account"],
            amount=validated_data["amount"],
            advance_date=validated_data.get("advance_date"),
            notes=validated_data.get("notes", ""),
            user=self.context["request"].user,
            ledger_account=validated_data.get("ledger_account"),
            idempotency_key=validated_data.get("idempotency_key") or "",
        )


class SupplierPaymentPostSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """ترحيل دفعة مورّد: تأكيد الرصيد السالب Boolean صريح لا نص."""

    confirm_negative_treasury = serializers.BooleanField(required=False, allow_null=True, default=None)


class RFQAwardSerializer(CompanyScopedRelatedFieldsMixin, serializers.Serializer):
    """ترسية عرض على طلب عرض سعر: معرّف العرض مطلوب."""

    quote = serializers.IntegerField(min_value=1)


class SupplierExchangeLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    company_lookups = {"invoice_line": "invoice"}

    product_name = serializers.CharField(source="product.name", read_only=True)
    unit_name = serializers.CharField(source="unit.name", read_only=True)

    class Meta:
        model = SupplierExchangeLine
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
            raise serializers.ValidationError({"quantity": "كمية بند التبديل يجب أن تكون أكبر من صفر."})
        unit_price = attrs.get("unit_price", getattr(self.instance, "unit_price", None))
        if unit_price is not None and Decimal(str(unit_price)) < 0:
            raise serializers.ValidationError({"unit_price": "سعر الوحدة لا يكون سالبًا."})
        return attrs


class SupplierExchangeSerializer(DocumentNumberMixin, CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """تبديل مورّد: مرتجع شراء + فاتورة بديل، والفرق وحده على حساب المورّد."""

    number = serializers.SerializerMethodField()
    lines = SupplierExchangeLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    purchase_invoice_number = serializers.CharField(source="purchase_invoice.number", read_only=True)
    purchase_return_number = serializers.CharField(source="purchase_return.number", read_only=True, default=None)
    replacement_invoice_number = serializers.CharField(
        source="replacement_invoice.number", read_only=True, default=None
    )

    class Meta:
        model = SupplierExchange
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "supplier",
            "supplier_name",
            "purchase_invoice",
            "purchase_invoice_number",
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
            "purchase_return",
            "purchase_return_number",
            "replacement_invoice",
            "replacement_invoice_number",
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
            "purchase_return",
            "replacement_invoice",
            "created_at",
        ]
        extra_kwargs = {
            "branch": {"required": False},
            "exchange_date": {"required": False},
            "supplier": {"required": False},
        }

    def validate(self, attrs):
        invoice = attrs.get("purchase_invoice", getattr(self.instance, "purchase_invoice", None))
        if invoice is None:
            raise serializers.ValidationError({"purchase_invoice": "التبديل يحتاج فاتورة الشراء الأصلية."})
        if invoice.status != PurchaseInvoice.Status.POSTED:
            raise serializers.ValidationError(
                {"purchase_invoice": "فاتورة الشراء الأصلية غير مرحّلة — لا يُبدّل على فاتورة لم تدخل المخزون."}
            )
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if branch is not None and invoice.branch_id != branch.pk:
            raise serializers.ValidationError({"branch": "فرع التبديل لا يطابق فرع فاتورة الشراء الأصلية."})
        if branch is None and invoice.branch_id is not None:
            attrs["branch"] = invoice.branch
        supplier = attrs.get("supplier", getattr(self.instance, "supplier", None))
        if supplier is not None and invoice.supplier_id != supplier.pk:
            raise serializers.ValidationError({"supplier": "مورّد التبديل لا يطابق مورّد فاتورة الشراء الأصلية."})
        if supplier is None:
            attrs["supplier"] = invoice.supplier
        lines = attrs.get("lines", [])
        if lines:
            sides = {line.get("side") for line in lines}
            if SupplierExchangeLine.Side.RETURNED not in sides:
                raise serializers.ValidationError({"lines": "أضف الصنف المُرتجع للمورّد."})
            if SupplierExchangeLine.Side.REPLACEMENT not in sides:
                raise serializers.ValidationError({"lines": "أضف الصنف البديل الذي يدخل المخزن."})
            invoiced = {}
            for invoice_line in invoice.lines.all():
                invoiced[invoice_line.product_id] = invoiced.get(invoice_line.product_id, Decimal("0")) + Decimal(
                    str(invoice_line.quantity)
                )
            for line in lines:
                if line.get("side") != SupplierExchangeLine.Side.RETURNED:
                    continue
                product = line.get("product")
                invoice_line = line.get("invoice_line")
                if invoice_line is not None:
                    if invoice_line.invoice_id != invoice.pk:
                        raise serializers.ValidationError(
                            {"lines": "بند فاتورة الشراء الأصلية لا ينتمي لفاتورة هذا التبديل."}
                        )
                    continue
                if product is not None and product.pk not in invoiced:
                    raise serializers.ValidationError({"lines": f"المنتج {product.name} ليس في فاتورة الشراء الأصلية."})
        return attrs

    def create(self, validated_data):
        from .services import compute_supplier_exchange_totals

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("التبديل يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("exchange_date", clock_today())
        validated_data.setdefault("supplier", validated_data["purchase_invoice"].supplier)
        with transaction.atomic():
            exchange = SupplierExchange.objects.create(**validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                invoice_line = line_data.get("invoice_line")
                unit_price = line_data.get("unit_price")
                if unit_price is None:
                    unit_price = invoice_line.unit_cost if invoice_line else product.purchase_price
                tax_rate = line_data.get("tax_rate")
                if tax_rate is None or (Decimal(str(tax_rate)) == 0 and invoice_line is not None):
                    tax_rate = invoice_line.tax_rate if invoice_line else product.tax_rate
                SupplierExchangeLine.objects.create(
                    exchange=exchange,
                    side=line_data["side"],
                    product=product,
                    invoice_line=invoice_line,
                    unit=line_data.get("unit"),
                    quantity=line_data["quantity"],
                    unit_price=unit_price,
                    tax_rate=tax_rate,
                )
            compute_supplier_exchange_totals(exchange)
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
        if "lines" in validated_data:
            raise serializers.ValidationError(
                {"lines": "تعديل بنود التبديل غير مدعوم — احذف المسودة وأنشئ تبديلًا جديدًا."}
            )
        if instance.status != SupplierExchange.Status.DRAFT:
            raise serializers.ValidationError({"detail": "لا يُعدَّل تبديل مرحّل — اعكسه بدلًا من تعديله."})
        return super().update(instance, validated_data)
