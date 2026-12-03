import datetime
from decimal import Decimal

from django.db import transaction
from rest_framework import serializers

from core.models import Company

from .models import Category, Product, SalesInvoice, SalesInvoiceLine, Stock
from .services import compute_invoice_totals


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
            "unit", "purchase_price", "sale_price", "tax_rate", "is_active",
        ]
        read_only_fields = ["company"]


class StockSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = Stock
        fields = ["id", "company", "branch", "branch_name", "product", "product_name", "quantity"]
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
            "unit_price", "price", "tax_rate", "line_total",
        ]
        read_only_fields = ["line_total"]
        extra_kwargs = {"unit_price": {"required": False}}

    def to_internal_value(self, data):
        data = dict(data) if hasattr(data, "keys") else data
        if "price" in data and "unit_price" not in data:
            data["unit_price"] = data.pop("price")
        return super().to_internal_value(data)


class SalesInvoiceSerializer(serializers.ModelSerializer):
    lines = SalesInvoiceLineSerializer(many=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = SalesInvoice
        fields = [
            "id", "company", "branch", "branch_name", "customer", "customer_name",
            "number", "invoice_date", "payment_method", "treasury_account",
            "status", "subtotal", "tax_total", "total", "journal_entry",
            "notes", "lines", "created_at",
        ]
        read_only_fields = [
            "company", "number", "status", "subtotal", "tax_total", "total",
            "journal_entry", "created_at",
        ]

    def validate(self, attrs):
        company = attrs.get("company") or self.context["request"].user.company
        for line in attrs.get("lines", []):
            product = line.get("product")
            if product is not None and product.company_id != company.pk:
                raise serializers.ValidationError("بند من شركة أخرى.")
        return attrs

    def create(self, validated_data):
        lines_data = validated_data.pop("lines", [])
        if not lines_data:
            raise serializers.ValidationError("الفاتورة تحتاج بندًا واحدًا على الأقل.")
        validated_data.setdefault("invoice_date", datetime.date.today())
        with transaction.atomic():
            company = validated_data["company"]
            locked = Company.objects.select_for_update().get(pk=company.pk)
            locked.invoice_counter += 1
            number = f"INV-{locked.invoice_counter:05d}"
            locked.save(update_fields=["invoice_counter"])
            invoice = SalesInvoice.objects.create(number=number, **validated_data)
            for line_data in lines_data:
                product = line_data["product"]
                SalesInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=line_data["quantity"],
                    unit_price=line_data.get("unit_price") or product.sale_price,
                    tax_rate=line_data.get("tax_rate", product.tax_rate),
                )
            compute_invoice_totals(invoice)
            invoice.save(update_fields=["subtotal", "tax_total", "total"])
        return invoice

    def update(self, instance, validated_data):
        if instance.status != SalesInvoice.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل فاتورة مرحّلة أو معكوسة.")
        lines_data = validated_data.pop("lines", None)
        with transaction.atomic():
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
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
                    )
            compute_invoice_totals(instance)
            instance.save()
        return instance
