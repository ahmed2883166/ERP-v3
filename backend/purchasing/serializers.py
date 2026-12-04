"""مسلسلات المشتريات."""
from rest_framework import serializers

from core.services import next_number

from .models import (
    PurchaseInvoice, PurchaseInvoiceLine, PurchaseOrder, PurchaseOrderLine,
    PurchaseReturn, PurchaseReturnLine, SupplierPayment,
)
from .services import purchase_invoice_payment_for


class PurchaseOrderLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = PurchaseOrderLine
        fields = ["id", "product", "product_name", "quantity",
                  "received_quantity", "unit_cost", "tax_rate", "line_total"]
        read_only_fields = ["received_quantity", "line_total"]


class PurchaseOrderSerializer(serializers.ModelSerializer):
    lines = PurchaseOrderLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = PurchaseOrder
        fields = ["id", "company", "branch", "branch_name", "supplier",
                  "supplier_name", "number", "order_date", "status",
                  "subtotal", "tax_total", "total", "notes", "lines",
                  "created_at"]
        read_only_fields = ["company", "number", "status", "subtotal", "tax_total",
                            "total", "created_at"]

    def create(self, validated_data):
        from .services import compute_totals

        lines_data = validated_data.pop("lines")
        validated_data["number"] = next_number(
            validated_data["company"], "purchase_order_counter", "PO")
        order = PurchaseOrder.objects.create(**validated_data)
        lines = [PurchaseOrderLine(order=order, **d) for d in lines_data]
        for line in lines:
            line.save()
        totals = compute_totals(lines)
        order.subtotal = totals["subtotal"]
        order.tax_total = totals["tax_total"]
        order.total = totals["total"]
        order.save(update_fields=["subtotal", "tax_total", "total"])
        return order

    def update(self, instance, validated_data):
        if instance.status != PurchaseOrder.Status.DRAFT:
            raise serializers.ValidationError(
                "لا يمكن تعديل أمر شراء بعد اعتماده.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            lines = [PurchaseOrderLine(order=instance, **d) for d in lines_data]
            for line in lines:
                line.save()
        from .services import compute_totals

        totals = compute_totals(instance.lines.all())
        instance.subtotal = totals["subtotal"]
        instance.tax_total = totals["tax_total"]
        instance.total = totals["total"]
        instance.save()
        return instance


class PurchaseInvoiceLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = PurchaseInvoiceLine
        fields = ["id", "product", "product_name", "purchase_order_line",
                  "quantity", "unit_cost", "tax_rate", "line_total"]
        read_only_fields = ["line_total"]


class PurchaseInvoiceSerializer(serializers.ModelSerializer):
    lines = PurchaseInvoiceLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    journal_number = serializers.CharField(
        source="journal_entry.number", read_only=True)
    # حالة السداد — محسوبة للعرض فقط (تخصيص مدفوعات المورّد FIFO)؛
    # انظر purchasing/services.py::purchase_invoice_payment_map.
    payment_status = serializers.SerializerMethodField()
    paid_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseInvoice
        fields = ["id", "company", "branch", "branch_name", "supplier",
                  "supplier_name", "purchase_order", "number",
                  "invoice_date", "due_date", "status", "subtotal", "tax_total",
                  "total", "journal_entry", "journal_number", "asset",
                  "notes", "lines", "created_at",
                  "payment_status", "paid_amount", "remaining_amount"]
        read_only_fields = ["company", "number", "status", "subtotal", "tax_total",
                            "total", "journal_entry", "asset", "created_at",
                            "payment_status", "paid_amount", "remaining_amount"]

    def _payment(self, obj):
        return purchase_invoice_payment_for(self.context, obj)

    def get_payment_status(self, obj):
        return self._payment(obj)["payment_status"]

    def get_paid_amount(self, obj):
        return str(self._payment(obj)["paid_amount"])

    def get_remaining_amount(self, obj):
        return str(self._payment(obj)["remaining_amount"])

    def create(self, validated_data):
        lines_data = validated_data.pop("lines")
        validated_data["number"] = next_number(
            validated_data["company"], "purchase_invoice_counter", "PI")
        # تاريخ الاستحقاق من شرط سداد المورّد إن لم يُرسل صراحةً.
        if "due_date" not in validated_data:
            from partners.services import due_date_for

            validated_data["due_date"] = due_date_for(
                validated_data.get("supplier"),
                validated_data.get("invoice_date"))
        invoice = PurchaseInvoice.objects.create(**validated_data)
        lines = [PurchaseInvoiceLine(invoice=invoice, **d) for d in lines_data]
        for line in lines:
            line.save()
        from .services import compute_totals

        totals = compute_totals(lines)
        invoice.subtotal = totals["subtotal"]
        invoice.tax_total = totals["tax_total"]
        invoice.total = totals["total"]
        invoice.save(update_fields=["subtotal", "tax_total", "total"])
        return invoice

    def update(self, instance, validated_data):
        if instance.status != PurchaseInvoice.Status.DRAFT:
            raise serializers.ValidationError(
                "لا يمكن تعديل فاتورة شراء بعد ترحيلها.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            lines = [PurchaseInvoiceLine(invoice=instance, **d) for d in lines_data]
            for line in lines:
                line.save()
        from .services import compute_totals

        totals = compute_totals(instance.lines.all())
        instance.subtotal = totals["subtotal"]
        instance.tax_total = totals["tax_total"]
        instance.total = totals["total"]
        instance.save()
        return instance


class PurchaseReturnLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = PurchaseReturnLine
        fields = ["id", "product", "product_name", "invoice_line",
                  "quantity", "unit_cost", "tax_rate", "line_total",
                  "removed_cost"]
        read_only_fields = ["line_total", "removed_cost"]


class PurchaseReturnSerializer(serializers.ModelSerializer):
    lines = PurchaseReturnLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    journal_number = serializers.CharField(
        source="journal_entry.number", read_only=True)

    class Meta:
        model = PurchaseReturn
        fields = ["id", "company", "branch", "branch_name", "supplier",
                  "supplier_name", "purchase_invoice", "number",
                  "return_date", "status", "subtotal", "tax_total",
                  "total", "journal_entry", "journal_number", "notes",
                  "lines", "created_at"]
        read_only_fields = ["company", "number", "status", "subtotal", "tax_total",
                            "total", "journal_entry", "created_at"]

    def create(self, validated_data):
        lines_data = validated_data.pop("lines")
        validated_data["number"] = next_number(
            validated_data["company"], "purchase_return_counter", "PR")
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

    def update(self, instance, validated_data):
        if instance.status != PurchaseReturn.Status.DRAFT:
            raise serializers.ValidationError(
                "لا يمكن تعديل مرتجع بعد ترحيله.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            lines = [PurchaseReturnLine(purchase_return=instance, **d)
                     for d in lines_data]
            for line in lines:
                line.save()
        from .services import compute_totals

        totals = compute_totals(instance.lines.all())
        instance.subtotal = totals["subtotal"]
        instance.tax_total = totals["tax_total"]
        instance.total = totals["total"]
        instance.save()
        return instance


class SupplierPaymentSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    treasury_name = serializers.CharField(
        source="treasury_account.name", read_only=True)

    class Meta:
        model = SupplierPayment
        fields = ["id", "company", "branch", "branch_name", "supplier",
                  "supplier_name", "treasury_account", "treasury_name",
                  "treasury_transaction", "number", "payment_date",
                  "amount", "notes", "created_at"]
        read_only_fields = ["company", "number", "treasury_transaction", "created_at"]
