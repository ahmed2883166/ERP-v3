"""مسلسلات المشتريات الداخلية."""

from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from .models import (
    CustomerRefund,
    LandedCostAllocation,
    LandedCostDocument,
    LandedCostLine,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    PurchaseServiceAcceptance,
    PurchaseServiceAcceptanceLine,
    SupplierRefund,
)
from .services import (
    customer_refunded_total,
    supplier_refunded_total,
)


class PurchaseRequisitionLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = PurchaseRequisitionLine
        fields = ["id", "product", "product_name", "quantity", "estimated_unit_cost", "line_total", "notes"]
        read_only_fields = ["line_total"]


class PurchaseRequisitionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = PurchaseRequisitionLineSerializer(many=True)
    requester_name = serializers.CharField(source="requester.username", read_only=True)
    reviewer_name = serializers.CharField(source="reviewer.username", read_only=True)

    def get_number(self, obj):
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return obj.display_number

    class Meta:
        model = PurchaseRequisition
        fields = [
            "id",
            "company",
            "branch",
            "number",
            "requisition_date",
            "department",
            "purpose",
            "status",
            "requester",
            "requester_name",
            "reviewer",
            "reviewer_name",
            "reviewed_at",
            "converted_rfq",
            "converted_order",
            "total",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "number",
            "status",
            "reviewer",
            "reviewed_at",
            "converted_rfq",
            "converted_order",
            "total",
            "created_at",
        ]
        # مقدِّم الطلب هو المستخدم الحالي ما لم يُرسَل صراحةً.
        extra_kwargs = {"requester": {"required": False}, "branch": {"required": False}}

    @staticmethod
    def _totals(lines):
        total = sum((Decimal(str(d["quantity"])) * Decimal(str(d["estimated_unit_cost"])) for d in lines), Decimal("0"))
        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def create(self, validated_data):
        lines_data = validated_data.pop("lines")
        request = self.context.get("request")
        if request is not None and getattr(request, "user", None) is not None and request.user.is_authenticated:
            # مقدِّم الطلب هو المنشئ فعلًا — لا انتحال يلتف على فصل المهام.
            validated_data["requester"] = request.user
        # بلا رقم عند الإنشاء: رقم الطلب يُستهلك عند تقديمه (أول خروج من المسودة).
        req = PurchaseRequisition.objects.create(**validated_data)
        for d in lines_data:
            PurchaseRequisitionLine(requisition=req, **d).save()
        req.total = self._totals(lines_data)
        req.save(update_fields=["total"])
        return req

    def update(self, instance, validated_data):
        validated_data.pop("requester", None)
        if instance.status != PurchaseRequisition.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل طلب بعد تقديمه.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            for d in lines_data:
                PurchaseRequisitionLine(requisition=instance, **d).save()
            instance.total = self._totals(lines_data)
        instance.save()
        return instance


class LandedCostLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = LandedCostLine
        fields = ["id", "kind", "description", "amount"]


class LandedCostAllocationSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند فاتورة الشراء: يُقيَّد بشركة توزيع التكلفة عبر فاتورته (SEC-03).
    company_lookups = {"invoice_line": "invoice"}

    product_name = serializers.CharField(source="product.name", read_only=True)
    invoice_line_total = serializers.CharField(source="invoice_line.line_total", read_only=True)

    class Meta:
        model = LandedCostAllocation
        fields = [
            "id",
            "invoice_line",
            "product",
            "product_name",
            "invoice_line_total",
            "allocated_amount",
            "cost_method",
            "basis_weight",
            "remaining_quantity",
            "consumed_quantity",
            "unit_extra",
            "old_unit_cost",
            "new_unit_cost",
            "warehouse",
            "batch_number",
            "batch_unit_delta",
        ]


class LandedCostDocumentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    cost_lines = LandedCostLineSerializer(many=True)
    allocations = LandedCostAllocationSerializer(many=True, read_only=True)
    invoice_number = serializers.CharField(source="purchase_invoice.number", read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True)

    def get_number(self, obj):
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return obj.display_number

    class Meta:
        model = LandedCostDocument
        fields = [
            "id",
            "company",
            "branch",
            "purchase_invoice",
            "invoice_number",
            "supplier",
            "supplier_name",
            "number",
            "document_date",
            "allocation_basis",
            "status",
            "total_amount",
            "journal_entry",
            "journal_number",
            "posted_at",
            "notes",
            "cost_lines",
            "allocations",
            "created_at",
        ]
        read_only_fields = ["company", "status", "total_amount", "journal_entry", "posted_at", "created_at"]
        # المستحق له افتراضيًا مورّد فاتورة الشراء.
        extra_kwargs = {"supplier": {"required": False}, "branch": {"required": False}}

    def create(self, validated_data):
        cost_lines = validated_data.pop("cost_lines")
        if validated_data.get("supplier") is None:
            validated_data["supplier"] = validated_data["purchase_invoice"].supplier
        # بلا رقم عند الإنشاء: رقم المستند يُستهلك عند ترحيله.
        doc = LandedCostDocument.objects.create(**validated_data)
        total = Decimal("0")
        for d in cost_lines:
            LandedCostLine(document=doc, **d).save()
            total += Decimal(str(d["amount"]))
        doc.total_amount = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        doc.save(update_fields=["total_amount"])
        return doc

    @transaction.atomic
    def update(self, instance, validated_data):
        if instance.status != LandedCostDocument.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل مستند تكاليف بعد ترحيله.")
        cost_lines = validated_data.pop("cost_lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if cost_lines is not None:
            instance.cost_lines.all().delete()
            total = Decimal("0")
            for d in cost_lines:
                LandedCostLine(document=instance, **d).save()
                total += Decimal(str(d["amount"]))
            instance.total_amount = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        instance.save()
        return instance


class CustomerRefundSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    receipt_number = serializers.CharField(source="receipt.number", read_only=True)
    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    journal_number = serializers.SerializerMethodField()
    receipt_remaining = serializers.SerializerMethodField()

    def get_number(self, obj):
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return obj.display_number

    class Meta:
        model = CustomerRefund
        fields = [
            "id",
            "company",
            "branch",
            "customer",
            "customer_name",
            "receipt",
            "receipt_number",
            "receipt_remaining",
            "treasury_account",
            "treasury_name",
            "treasury_transaction",
            "number",
            "refund_date",
            "amount",
            "status",
            "journal_number",
            "notes",
            "created_at",
        ]
        read_only_fields = ["company", "status", "treasury_transaction", "created_at"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def get_journal_number(self, obj):
        txn = obj.treasury_transaction
        if txn is not None and txn.journal_entry_id:
            return txn.journal_entry.number
        return None

    def get_receipt_remaining(self, obj):
        remaining = (obj.receipt.amount - customer_refunded_total(obj.receipt)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return str(remaining)

    def create(self, validated_data):
        # بلا رقم عند الإنشاء: رقم الاسترداد يُستهلك عند ترحيله.
        return CustomerRefund.objects.create(**validated_data)

    def update(self, instance, validated_data):
        if instance.status != CustomerRefund.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل استرداد بعد ترحيله.")
        return super().update(instance, validated_data)


class SupplierRefundSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    return_number = serializers.SerializerMethodField()

    def get_return_number(self, obj):
        """رقم المستند المرتبط للعرض — «مسودة #<id>» قبل الترقيم."""
        related = obj.purchase_return
        return related.display_number if related is not None else ""

    treasury_name = serializers.CharField(source="treasury_account.name", read_only=True)
    journal_number = serializers.SerializerMethodField()
    return_remaining = serializers.SerializerMethodField()

    def get_number(self, obj):
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return obj.display_number

    class Meta:
        model = SupplierRefund
        fields = [
            "id",
            "company",
            "branch",
            "supplier",
            "supplier_name",
            "purchase_return",
            "return_number",
            "return_remaining",
            "method",
            "treasury_account",
            "treasury_name",
            "treasury_transaction",
            "number",
            "refund_date",
            "amount",
            "status",
            "journal_number",
            "notes",
            "created_at",
        ]
        read_only_fields = ["company", "status", "treasury_transaction", "created_at"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def get_journal_number(self, obj):
        txn = obj.treasury_transaction
        if txn is not None and txn.journal_entry_id:
            return txn.journal_entry.number
        return None

    def get_return_remaining(self, obj):
        remaining = (obj.purchase_return.total - supplier_refunded_total(obj.purchase_return)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return str(remaining)

    def create(self, validated_data):
        # بلا رقم عند الإنشاء: رقم الاسترداد يُستهلك عند ترحيله.
        return SupplierRefund.objects.create(**validated_data)

    def update(self, instance, validated_data):
        if instance.status != SupplierRefund.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل استرداد بعد ترحيله.")
        return super().update(instance, validated_data)


class PurchaseServiceAcceptanceLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند أمر الشراء: يُقيَّد بشركة محضر الاستلام عبر أمره (SEC-03).
    company_lookups = {"purchase_order_line": "order"}

    product_name = serializers.CharField(source="purchase_order_line.product.name", read_only=True)

    class Meta:
        model = PurchaseServiceAcceptanceLine
        fields = ["id", "purchase_order_line", "product_name", "quantity_accepted", "notes"]


class PurchaseServiceAcceptanceSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    number = serializers.SerializerMethodField()
    lines = PurchaseServiceAcceptanceLineSerializer(many=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    order_number = serializers.SerializerMethodField()

    def get_order_number(self, obj):
        """رقم المستند المرتبط للعرض — «مسودة #<id>» قبل الترقيم."""
        related = obj.purchase_order
        return related.display_number if related is not None else ""

    received_by_name = serializers.CharField(source="received_by.username", read_only=True)

    def get_number(self, obj):
        """رقم المستند للعرض — «مسودة #<id>» قبل الترقيم."""
        return obj.display_number

    class Meta:
        model = PurchaseServiceAcceptance
        fields = [
            "id",
            "company",
            "branch",
            "supplier",
            "supplier_name",
            "purchase_order",
            "order_number",
            "number",
            "acceptance_date",
            "status",
            "received_by",
            "received_by_name",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = ["company", "status", "received_by", "created_at"]
        # الفرع يُملأ من فرع المستخدم عند الإنشاء (fill_branch) إن لم يُرسل.
        extra_kwargs = {"branch": {"required": False}}

    def validate(self, attrs):
        order = attrs.get("purchase_order") or getattr(self.instance, "purchase_order", None)
        lines = attrs.get("lines") or []
        for d in lines:
            pol = d["purchase_order_line"]
            if order is not None and pol.order_id != order.pk:
                raise serializers.ValidationError(f"بند أمر الشراء {pol.pk} لا يتبع الأمر {order.number}.")
        # مورد الاستلام وفرعه هما مورد أمر الشراء وفرعه: استلام باسم مورد
        # آخر يفتح باب فاتورة خدمة على أمر غيره، وفرع مختلف يفصل الاستلام
        # عن الأمر في تقارير الفروع. يُفحص عند الإنشاء والتعديل معًا.
        if order is not None:
            supplier = attrs.get("supplier") or getattr(self.instance, "supplier", None)
            branch = attrs.get("branch") or getattr(self.instance, "branch", None)
            if supplier is not None and supplier.pk != order.supplier_id:
                raise serializers.ValidationError("مورد الاستلام لا يطابق مورد أمر الشراء.")
            if branch is not None and order.branch_id is not None and branch.pk != order.branch_id:
                raise serializers.ValidationError("فرع الاستلام لا يطابق فرع أمر الشراء.")
        return attrs

    def create(self, validated_data):
        lines_data = validated_data.pop("lines")
        request = self.context.get("request")
        if request is not None and getattr(request, "user", None) is not None and request.user.is_authenticated:
            validated_data["created_by"] = request.user
        # بلا رقم عند الإنشاء: رقم الاستلام يُستهلك عند اعتماده.
        acc = PurchaseServiceAcceptance.objects.create(**validated_data)
        for d in lines_data:
            PurchaseServiceAcceptanceLine(acceptance=acc, **d).save()
        return acc

    def update(self, instance, validated_data):
        if instance.status != PurchaseServiceAcceptance.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل استلام بعد اعتماده.")
        lines_data = validated_data.pop("lines", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if lines_data is not None:
            instance.lines.all().delete()
            for d in lines_data:
                PurchaseServiceAcceptanceLine(acceptance=instance, **d).save()
        instance.save()
        return instance
