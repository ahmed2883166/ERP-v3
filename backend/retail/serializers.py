import datetime
from decimal import Decimal

from django.db import transaction
from rest_framework import serializers

from core.models import Company

from .models import (
    Category, CustomerReceipt, PosSession, Product, SalesInvoice,
    SalesInvoiceLine, SalesOrder, SalesOrderLine, SalesPayment, SalesQuotation,
    SalesQuotationLine, SalesReturn, SalesReturnLine, Stock, StockAdjustment,
    StockAdjustmentLine, StockCostLayer, StockMovement, StockTransfer,
    StockTransferLine,
)
from .services import compute_invoice_totals, sales_invoice_payment_for


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "company", "name", "parent", "description"]
        read_only_fields = ["company"]


class ProductSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Product
        fields = [
            "id", "company", "category", "category_name", "name", "sku", "barcode",
            "unit", "purchase_price", "sale_price", "tax_rate",
            "cost_method", "standard_cost", "reorder_level", "is_active",
        ]
        read_only_fields = ["company"]


class StockSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = Stock
        fields = [
            "id", "company", "branch", "branch_name", "product", "product_name",
            "quantity", "average_cost",
        ]
        read_only_fields = ["company", "average_cost"]


class StockCostLayerSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = StockCostLayer
        fields = [
            "id", "company", "branch", "branch_name", "product", "product_name",
            "quantity", "unit_cost", "source_type", "source_id", "created_at",
        ]
        read_only_fields = ["company"]


class StockMovementSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id", "company", "branch", "branch_name", "product", "product_name",
            "kind", "quantity", "unit_cost", "total_cost",
            "source_type", "source_id", "created_at",
        ]
        read_only_fields = ["company"]


class SalesInvoiceLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    # alias للواجهة: تقبل "price" كبديل لـ unit_price
    price = serializers.DecimalField(
        max_digits=14, decimal_places=2, write_only=True, required=False
    )

    class Meta:
        model = SalesInvoiceLine
        fields = [
            "id", "product", "product_name", "quantity",
            "unit_price", "price", "tax_rate", "discount_amount", "line_total",
            "unit_cost", "cogs_amount",
        ]
        read_only_fields = ["line_total", "unit_cost", "cogs_amount"]
        extra_kwargs = {"unit_price": {"required": False}}

    def to_internal_value(self, data):
        data = dict(data) if hasattr(data, "keys") else data
        if "price" in data and "unit_price" not in data:
            data["unit_price"] = data.pop("price")
        return super().to_internal_value(data)


class SalesPaymentSerializer(serializers.ModelSerializer):
    treasury_account_name = serializers.CharField(
        source="treasury_account.name", read_only=True
    )

    class Meta:
        model = SalesPayment
        fields = [
            "id", "invoice", "treasury_account", "treasury_account_name",
            "method", "amount",
        ]
        read_only_fields = ["invoice"]


class SalesInvoiceSerializer(serializers.ModelSerializer):
    lines = SalesInvoiceLineSerializer(many=True)
    payments = SalesPaymentSerializer(many=True, required=False)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    approved_by_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    # حالة السداد — محسوبة للعرض فقط (دفعات مباشرة + تخصيص إيصالات
    # العميل FIFO)؛ انظر retail/services.py::sales_invoice_payment_map.
    payment_status = serializers.SerializerMethodField()
    paid_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()

    class Meta:
        model = SalesInvoice
        fields = [
            "id", "company", "branch", "branch_name", "customer", "customer_name",
            "sales_order", "number", "invoice_date", "due_date", "payment_method",
            "treasury_account", "status", "subtotal", "discount_total",
            "tax_total", "total", "currency", "exchange_rate",
            "subtotal_fc", "discount_total_fc", "tax_total_fc", "total_fc",
            "wht_rate", "wht_amount", "wht_amount_fc",
            "journal_entry", "notes", "lines",
            "payments", "created_at", "rejection_reason", "approved_by",
            "approved_by_name", "approved_at", "created_by", "created_by_name",
            "payment_status", "paid_amount", "remaining_amount",
        ]
        read_only_fields = [
            "company", "number", "status", "subtotal", "tax_total", "total",
            "subtotal_fc", "tax_total_fc", "total_fc",
            "wht_amount", "wht_amount_fc",
            "journal_entry", "created_at", "sales_order", "rejection_reason",
            "approved_by", "approved_by_name", "approved_at",
            "created_by", "created_by_name",
            "payment_status", "paid_amount", "remaining_amount",
        ]

    def _payment(self, obj):
        return sales_invoice_payment_for(self.context, obj)

    def get_payment_status(self, obj):
        return self._payment(obj)["payment_status"]

    def get_paid_amount(self, obj):
        return str(self._payment(obj)["paid_amount"])

    def get_remaining_amount(self, obj):
        return str(self._payment(obj)["remaining_amount"])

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

    def validate(self, attrs):
        company = attrs.get("company") or self.context["request"].user.company
        for line in attrs.get("lines", []):
            product = line.get("product")
            if product is not None and product.company_id != company.pk:
                raise serializers.ValidationError("بند من شركة أخرى.")
        return attrs

    def create(self, validated_data):
        lines_data = validated_data.pop("lines", [])
        payments_data = validated_data.pop("payments", [])
        if not lines_data:
            raise serializers.ValidationError("الفاتورة تحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("invoice_date", datetime.date.today())
        # تاريخ الاستحقاق من شرط سداد العميل إن لم يُرسل صراحةً.
        if "due_date" not in validated_data:
            from partners.services import due_date_for

            validated_data["due_date"] = due_date_for(
                validated_data.get("customer"),
                validated_data["invoice_date"])
        # الخصم المُدخل بعملة الفاتورة: الحقل discount_total في الطلب
        # هو خصم بعملة الفاتورة — يُحفظ في discount_total_fc، ويُحسب
        # الأساسي (discount_total) في compute_invoice_totals.
        # خصم العميل التلقائي: يُطبَّق فقط إن لم يُرسل خصم في الطلب
        # (خصم صريح يلغي خصم العميل، ويمكن تعديله بعدها من الصفحة).
        auto_discount = "discount_total" not in validated_data
        discount_input = validated_data.pop("discount_total", None)
        # عملة أجنبية بلا سعر صريح: سعر الصرف الفعّال في تاريخ الفاتورة،
        # وإن لم يوجد يُرفض الإنشاء (لا سعر خاطئ بصمت).
        currency = validated_data.get("currency")
        if currency is not None:
            from currency.services import resolve_rate_for_invoice

            try:
                _, rate = resolve_rate_for_invoice(
                    validated_data["company"], currency,
                    validated_data.get("invoice_date", datetime.date.today()),
                    validated_data.get("exchange_rate"))
            except ValueError as exc:
                raise serializers.ValidationError(str(exc))
            validated_data["exchange_rate"] = rate
        else:
            validated_data["exchange_rate"] = Decimal("1")
        with transaction.atomic():
            company = validated_data["company"]
            locked = Company.objects.select_for_update().get(pk=company.pk)
            locked.invoice_counter += 1
            number = f"INV-{locked.invoice_counter:05d}"
            locked.save(update_fields=["invoice_counter"])
            invoice = SalesInvoice.objects.create(number=number, **validated_data)
            if discount_input is not None:
                invoice.discount_total_fc = Decimal(str(discount_input))
            for line_data in lines_data:
                product = line_data["product"]
                SalesInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=line_data["quantity"],
                    unit_price=line_data.get("unit_price") or product.sale_price,
                    tax_rate=line_data.get("tax_rate", product.tax_rate),
                    discount_amount=line_data.get("discount_amount") or Decimal("0"),
                )
            for pay_data in payments_data:
                SalesPayment.objects.create(invoice=invoice, **pay_data)
            if auto_discount:
                from partners.services import customer_discount_amount

                subtotal = sum(
                    (line.line_total for line in invoice.lines.all()),
                    Decimal("0"))
                invoice.discount_total_fc = customer_discount_amount(
                    invoice.customer, subtotal)
            compute_invoice_totals(invoice)
            invoice.save(update_fields=["subtotal", "discount_total", "tax_total", "total",
                                        "subtotal_fc", "discount_total_fc", "tax_total_fc",
                                        "total_fc", "wht_amount", "wht_amount_fc"])
        return invoice

    def update(self, instance, validated_data):
        # التعديل مسموح في المسودة والمرفوضة فقط: الفاتورة بانتظار الاعتماد
        # مقفلة حتى يقرر المدير، والمعتمدة/المرحّلة/المعكوسة لا تُعدَّل.
        if instance.status not in (SalesInvoice.Status.DRAFT, SalesInvoice.Status.REJECTED):
            raise serializers.ValidationError(
                "لا يمكن تعديل فاتورة بانتظار الاعتماد أو معتمدة أو مرحّلة أو معكوسة.")
        lines_data = validated_data.pop("lines", None)
        payments_data = validated_data.pop("payments", None)
        # الخصم المُدخل بعملة الفاتورة — يُحفظ في discount_total_fc.
        discount_input = validated_data.pop("discount_total", None)
        # تغيير العملة أو التاريخ بلا سعر صريح: سعر الصرف الفعّال،
        # وإن لم يوجد يُرفض التعديل.
        new_currency = validated_data.get("currency", instance.currency)
        if new_currency is not None and (
                "currency" in validated_data or "invoice_date" in validated_data):
            from currency.services import resolve_rate_for_invoice

            try:
                _, rate = resolve_rate_for_invoice(
                    instance.company, new_currency,
                    validated_data.get("invoice_date", instance.invoice_date),
                    validated_data.get("exchange_rate"))
            except ValueError as exc:
                raise serializers.ValidationError(str(exc))
            validated_data["exchange_rate"] = rate
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            if discount_input is not None:
                instance.discount_total_fc = Decimal(str(discount_input))
            if lines_data is not None:
                instance.lines.all().delete()
                for line_data in lines_data:
                    product = line_data["product"]
                    SalesInvoiceLine.objects.create(
                        invoice=instance,
                        product=product,
                        quantity=line_data["quantity"],
                        unit_price=line_data.get("unit_price") or product.sale_price,
                        tax_rate=line_data.get("tax_rate", product.tax_rate),
                        discount_amount=line_data.get("discount_amount") or Decimal("0"),
                    )
            if payments_data is not None:
                instance.payments.all().delete()
                for pay_data in payments_data:
                    SalesPayment.objects.create(invoice=instance, **pay_data)
            compute_invoice_totals(instance)
            instance.save()
        return instance


# ---------------------------------------------------------------------------
# عروض الأسعار وأوامر البيع
# ---------------------------------------------------------------------------

class SalesQuotationLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SalesQuotationLine
        fields = [
            "id", "product", "product_name", "quantity", "unit_price",
            "tax_rate", "discount_amount", "line_total",
        ]
        read_only_fields = ["line_total"]


class SalesQuotationSerializer(serializers.ModelSerializer):
    lines = SalesQuotationLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = SalesQuotation
        fields = [
            "id", "company", "branch", "branch_name", "customer", "customer_name",
            "number", "quotation_date", "valid_until", "status",
            "subtotal", "discount_total", "tax_total", "total", "notes",
            "lines", "created_at",
        ]
        read_only_fields = [
            "company", "number", "status", "subtotal", "tax_total", "total", "created_at",
        ]

    def create(self, validated_data):
        from .services import compute_quotation_totals, _next_number

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("العرض يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("quotation_date", datetime.date.today())
        with transaction.atomic():
            company = validated_data["company"]
            number = _next_number(company, "quotation_counter", "QUOT")
            quotation = SalesQuotation.objects.create(number=number, **validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                SalesQuotationLine.objects.create(
                    quotation=quotation, product=product,
                    quantity=line_data["quantity"],
                    unit_price=line_data.get("unit_price") or product.sale_price,
                    tax_rate=line_data.get("tax_rate", product.tax_rate),
                    discount_amount=line_data.get("discount_amount") or Decimal("0"),
                )
            compute_quotation_totals(quotation)
            quotation.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        return quotation

    def update(self, instance, validated_data):
        from .services import compute_quotation_totals

        if instance.status not in (
            SalesQuotation.Status.DRAFT, SalesQuotation.Status.SENT,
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
                        quotation=instance, product=product,
                        quantity=line_data["quantity"],
                        unit_price=line_data.get("unit_price") or product.sale_price,
                        tax_rate=line_data.get("tax_rate", product.tax_rate),
                        discount_amount=line_data.get("discount_amount") or Decimal("0"),
                    )
            compute_quotation_totals(instance)
            instance.save()
        return instance


class SalesOrderLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SalesOrderLine
        fields = [
            "id", "product", "product_name", "quantity", "invoiced_quantity",
            "unit_price", "tax_rate", "discount_amount", "line_total",
        ]
        read_only_fields = ["line_total", "invoiced_quantity"]


class SalesOrderSerializer(serializers.ModelSerializer):
    lines = SalesOrderLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = SalesOrder
        fields = [
            "id", "company", "branch", "branch_name", "customer", "customer_name",
            "quotation", "number", "order_date", "status",
            "subtotal", "discount_total", "tax_total", "total", "notes",
            "lines", "created_at",
        ]
        read_only_fields = [
            "company", "number", "status", "subtotal", "tax_total", "total", "created_at",
        ]

    def create(self, validated_data):
        from .services import compute_order_totals, _next_number

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("الأمر يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("order_date", datetime.date.today())
        with transaction.atomic():
            company = validated_data["company"]
            number = _next_number(company, "sales_order_counter", "SO")
            order = SalesOrder.objects.create(number=number, **validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                SalesOrderLine.objects.create(
                    order=order, product=product,
                    quantity=line_data["quantity"],
                    unit_price=line_data.get("unit_price") or product.sale_price,
                    tax_rate=line_data.get("tax_rate", product.tax_rate),
                    discount_amount=line_data.get("discount_amount") or Decimal("0"),
                )
            compute_order_totals(order)
            order.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        return order

    def update(self, instance, validated_data):
        from .services import compute_order_totals

        if instance.status not in (
            SalesOrder.Status.DRAFT, SalesOrder.Status.CONFIRMED,
        ):
            raise serializers.ValidationError("لا يمكن تعديل أمر بهذه الحالة.")
        lines_data = validated_data.pop("lines", None)
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            if lines_data is not None:
                instance.lines.all().delete()
                for line_data in lines_data:
                    product = line_data["product"]
                    SalesOrderLine.objects.create(
                        order=instance, product=product,
                        quantity=line_data["quantity"],
                        unit_price=line_data.get("unit_price") or product.sale_price,
                        tax_rate=line_data.get("tax_rate", product.tax_rate),
                        discount_amount=line_data.get("discount_amount") or Decimal("0"),
                    )
            compute_order_totals(instance)
            instance.save()
        return instance


# ---------------------------------------------------------------------------
# مرتجعات المبيعات
# ---------------------------------------------------------------------------

class SalesReturnLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SalesReturnLine
        fields = [
            "id", "product", "product_name", "invoice_line", "quantity",
            "unit_price", "tax_rate", "discount_amount", "line_total",
            "unit_cost", "cogs_amount",
        ]
        read_only_fields = ["line_total", "unit_cost", "cogs_amount"]


class SalesReturnSerializer(serializers.ModelSerializer):
    lines = SalesReturnLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = SalesReturn
        fields = [
            "id", "company", "branch", "branch_name", "customer", "customer_name",
            "sales_invoice", "treasury_account", "number", "return_date",
            "status", "subtotal", "discount_total", "tax_total", "total",
            "journal_entry", "notes", "lines", "created_at",
        ]
        read_only_fields = [
            "company", "number", "status", "subtotal", "tax_total", "total",
            "journal_entry", "created_at",
        ]

    def create(self, validated_data):
        from .services import compute_return_totals, _next_number

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("المرتجع يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("return_date", datetime.date.today())
        with transaction.atomic():
            company = validated_data["company"]
            number = _next_number(company, "sales_return_counter", "SR")
            sales_return = SalesReturn.objects.create(number=number, **validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                invoice_line = line_data.get("invoice_line")
                SalesReturnLine.objects.create(
                    sales_return=sales_return, product=product,
                    invoice_line=invoice_line,
                    quantity=line_data["quantity"],
                    unit_price=line_data.get("unit_price")
                    or (invoice_line.unit_price if invoice_line else product.sale_price),
                    tax_rate=line_data.get(
                        "tax_rate",
                        invoice_line.tax_rate if invoice_line else product.tax_rate,
                    ),
                    discount_amount=line_data.get("discount_amount") or Decimal("0"),
                    unit_cost=invoice_line.unit_cost if invoice_line else Decimal("0"),
                )
            compute_return_totals(sales_return)
            sales_return.save(update_fields=["subtotal", "discount_total", "tax_total", "total"])
        return sales_return


# ---------------------------------------------------------------------------
# إيصالات العملاء
# ---------------------------------------------------------------------------

class CustomerReceiptSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_account_name = serializers.CharField(
        source="treasury_account.name", read_only=True
    )

    class Meta:
        model = CustomerReceipt
        fields = [
            "id", "company", "branch", "branch_name", "customer", "customer_name",
            "treasury_account", "treasury_account_name", "treasury_transaction",
            "number", "receipt_date", "amount", "notes", "created_at",
        ]
        read_only_fields = ["company", "number", "treasury_transaction", "created_at"]

    def create(self, validated_data):
        from .services import create_customer_receipt

        company = validated_data.pop("company", None) or self.context["request"].user.company
        validated_data.setdefault("receipt_date", datetime.date.today())
        return create_customer_receipt(
            company=company,
            branch=validated_data["branch"],
            customer=validated_data["customer"],
            treasury_account=validated_data["treasury_account"],
            amount=validated_data["amount"],
            receipt_date=validated_data.get("receipt_date"),
            notes=validated_data.get("notes", ""),
            created_by=self.context["request"].user,
        )


# ---------------------------------------------------------------------------
# تحويلات وتسويات المخزون
# ---------------------------------------------------------------------------

class StockTransferLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = StockTransferLine
        fields = ["id", "product", "product_name", "quantity", "unit_cost"]
        read_only_fields = ["unit_cost"]


class StockTransferSerializer(serializers.ModelSerializer):
    lines = StockTransferLineSerializer(many=True)
    from_branch_name = serializers.CharField(source="from_branch.name", read_only=True)
    to_branch_name = serializers.CharField(source="to_branch.name", read_only=True)

    class Meta:
        model = StockTransfer
        fields = [
            "id", "company", "from_branch", "from_branch_name",
            "to_branch", "to_branch_name", "number", "transfer_date",
            "status", "notes", "lines", "created_at",
        ]
        read_only_fields = ["company", "number", "status", "created_at"]

    def validate(self, attrs):
        if attrs.get("from_branch") == attrs.get("to_branch"):
            raise serializers.ValidationError("فرع المصدر والوجهة هما نفس الفرع.")
        return attrs

    def create(self, validated_data):
        from .services import _next_number

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("التحويل يحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("transfer_date", datetime.date.today())
        with transaction.atomic():
            company = validated_data["company"]
            number = _next_number(company, "transfer_counter", "TRF")
            transfer = StockTransfer.objects.create(number=number, **validated_data)
            for line_data in lines_data:
                StockTransferLine.objects.create(transfer=transfer, **line_data)
        return transfer


class StockAdjustmentLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = StockAdjustmentLine
        fields = [
            "id", "product", "product_name", "system_quantity",
            "counted_quantity", "unit_cost", "difference", "difference_value",
        ]
        read_only_fields = ["system_quantity", "unit_cost", "difference", "difference_value"]


class StockAdjustmentSerializer(serializers.ModelSerializer):
    lines = StockAdjustmentLineSerializer(many=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = StockAdjustment
        fields = [
            "id", "company", "branch", "branch_name", "kind", "number",
            "adjustment_date", "status", "journal_entry", "notes",
            "lines", "created_at",
        ]
        read_only_fields = ["company", "number", "status", "journal_entry", "created_at"]

    def create(self, validated_data):
        from .services import _next_number

        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("التسوية تحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("adjustment_date", datetime.date.today())
        with transaction.atomic():
            company = validated_data["company"]
            number = _next_number(company, "adjustment_counter", "ADJ")
            adjustment = StockAdjustment.objects.create(number=number, **validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                stock = Stock.objects.filter(
                    company=company, branch=adjustment.branch, product=product
                ).first()
                StockAdjustmentLine.objects.create(
                    adjustment=adjustment, product=product,
                    system_quantity=stock.quantity if stock else Decimal("0"),
                    counted_quantity=line_data["counted_quantity"],
                )
        return adjustment


# ---------------------------------------------------------------------------
# جلسات نقاط البيع
# ---------------------------------------------------------------------------

class PosSessionSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_account_name = serializers.CharField(
        source="treasury_account.name", read_only=True
    )

    class Meta:
        model = PosSession
        fields = [
            "id", "company", "branch", "branch_name",
            "treasury_account", "treasury_account_name", "status",
            "opening_balance", "opened_at", "closed_at",
            "counted_cash", "expected_cash", "cash_difference",
        ]
        read_only_fields = [
            "company", "status", "opened_at", "closed_at",
            "counted_cash", "expected_cash", "cash_difference",
        ]
