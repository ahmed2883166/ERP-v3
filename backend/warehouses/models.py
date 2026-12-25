"""نماذج المخازن ومواقع التخزين — حزمة النواقص العشرة (البند 4).


- المخزن (Warehouse): كود + فرع + مخزن عابر + مخزن افتراضي للفرع.
- موقع التخزين (StorageLocation): منطقة/رف/خانة هرمية داخل مخزن.
- تحويل المخازن (WarehouseTransfer): نقل كمية + تكلفة بين مخزنين
  (داخل الفرع نفسه أو بين فرعين) — بلا قيد (نفس الشركة).

قاعدة المخزن الافتراضي: لكل فرع مخزن افتراضي واحد (is_default) يُنشأ
تلقائيًا عند أول حاجة إليه (أول حركة مخزون بلا مخزن محدد) وعند الترحيل
البياني للبيانات القديمة. كل مسارات المخزون القائمة تمر عبر محرك التكلفة
(retail.costing) الذي يحلّ المخزن المفقود إلى الافتراضي — فالبيانات
والاختبارات القديمة تستمر بلا تغيير.
"""

from core.models import NumberedDocumentMixin

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class Warehouse(models.Model):
    """مخزن داخل فرع — وحدة التخزين التي تُقاس عليها الأرصدة وطبقات التكلفة."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="warehouses",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="warehouses",
    )
    code = models.CharField("الكود", max_length=32)
    name = models.CharField("اسم المخزن", max_length=128)
    # مخزن عابر (ترانزيت): مخزن وسيط للبضاعة في الطريق بين مخزنين/فرعين —
    # رصيده مؤقت بطبيعته ولا يُحتسب مخزونًا متاحًا للبيع.
    is_transit = models.BooleanField("مخزن عابر (ترانزيت)", default=False)
    # المخزن الافتراضي للفرع — مخزن الفرع الرئيسي الذي تستقبله كل
    # الحركات القديمة/بلا مخزن محدد. واحد فقط لكل فرع.
    is_default = models.BooleanField("المخزن الافتراضي للفرع", default=False)
    is_active = models.BooleanField("نشط", default=True)
    address = models.TextField("العنوان", blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مخزن"
        verbose_name_plural = "المخازن"
        unique_together = [("company", "branch", "code")]
        ordering = ["branch__name", "name"]

    def __str__(self):
        return f"{self.name} ({self.code}) — {self.branch.name}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            # مخزن افتراضي واحد فقط لكل فرع.
            Warehouse.objects.filter(
                branch=self.branch,
                is_default=True,
            ).exclude(pk=self.pk).update(is_default=False)


class StorageLocation(models.Model):
    """موقع تخزين هرمي داخل مخزن: منطقة ← رف ← خانة (Bin)."""

    # فرع الموقع هو فرع مخزنه (لا حقل فرع على النموذج): بلا هذا المسار
    # يسقط حدث تدقيقه على فرع الفاعل فيظهر في فرع لا يملك الموقع ويغيب
    # عن الفرع الذي يملكه.
    audit_branch_field = "warehouse__branch"

    class Kind(models.TextChoices):
        ZONE = "ZONE", "منطقة"
        SHELF = "SHELF", "رف"
        BIN = "BIN", "خانة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="storage_locations",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.CASCADE,
        verbose_name="المخزن",
        related_name="locations",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="الموقع الأب",
        related_name="children",
    )
    code = models.CharField("الكود", max_length=32)
    name = models.CharField("اسم الموقع", max_length=128)
    kind = models.CharField(
        "النوع",
        max_length=8,
        choices=Kind.choices,
        default=Kind.SHELF,
    )
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "موقع تخزين"
        verbose_name_plural = "مواقع التخزين"
        unique_together = [("warehouse", "code")]
        ordering = ["warehouse__name", "code"]

    def __str__(self):
        return f"{self.warehouse.code}/{self.code} — {self.name}"

    @property
    def full_path(self) -> str:
        """المسار الكامل: مخزن / منطقة / رف / خانة."""
        parts = [self.code]
        node = self.parent
        seen = set()
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            parts.append(node.code)
            node = node.parent
        parts.append(self.warehouse.code)
        return " / ".join(reversed(parts))


class WarehouseTransfer(NumberedDocumentMixin, models.Model):
    """تحويل مخزون بين مخزنين — داخل الفرع نفسه أو بين فرعين.

    داخل الفرع: إجمالي مخزون الفرع لا يتغير (نقل بين مخزنيه فقط)،
    لكن طبقات التكلفة والأرصدة تنتقل من مخزن المصدر إلى مخزن الوجهة.
    بين فرعين: كتحويل الفرع القائم (كمية + تكلفة + تشغيلة/سيريال).
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="warehouse_transfers",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع (المصدر)",
        related_name="warehouse_transfers",
    )
    from_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.CASCADE,
        verbose_name="من مخزن",
        related_name="transfers_out",
    )
    to_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.CASCADE,
        verbose_name="إلى مخزن",
        related_name="transfers_in",
    )
    # الرقم يُمنح لحظة الترحيل لا لحظة الإنشاء: المسودة بلا رقم،
    # والفهرس الفريد الجزئي أدناه لا يقيّد إلا المرحّلة.
    number = models.CharField("رقم التحويل", max_length=32, blank=True)
    transfer_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    notes = models.TextField("ملاحظات", blank=True)
    # التحويل الأصلي الذي يعكس هذا المستند (تحويل عكسي). العكس يخصم
    # من طبقات التحويل الأصلي نفسها (source_type/source_id) لا من
    # أقدم طبقة في مخزن الوجهة — فالكمية تعود بعينها بتكلفتها.
    reverses = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="يعكس التحويل",
        related_name="reversals",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    def clean(self):
        super().clean()
        # M-109: المخزن العابر محطة عبور لا مخزن وجهة — التحويل إليه
        # يحبس المخزون في محطة لا يخرج منها تحويل عادي (لا مصدر لها).
        if self.from_warehouse_id and self.to_warehouse_id:
            if self.from_warehouse_id == self.to_warehouse_id:
                raise ValidationError({"to_warehouse": "مخزن المصدر والوجهة هما نفس المخزن."})
            if self.to_warehouse.is_transit:
                raise ValidationError(
                    {
                        "to_warehouse": "المخزن العابر محطة عبور ولا يصلح وجهة تحويل — اختر مخزنًا فعليًا في فرع الوجهة.",
                    }
                )

    class Meta:
        verbose_name = "تحويل مخازن"
        verbose_name_plural = "تحويلات المخازن"
        ordering = ["-transfer_date", "-id"]
        constraints = [
            # فهرس جزئي: المسودات كلها برقم فارغ ولا تتصادم، والمرحّلة
            # وحدها تتنافس على الرقم داخل الشركة.
            models.UniqueConstraint(
                fields=("company", "number"),
                condition=~models.Q(number=""),
                name="uq_warehouse_transfer_number",
            ),
        ]

    def __str__(self):
        return f"{self.number or f'مسودة #{self.pk}'} — {self.from_warehouse.code} ← {self.to_warehouse.code}"


class WarehouseTransferLine(models.Model):
    transfer = models.ForeignKey(
        WarehouseTransfer,
        on_delete=models.CASCADE,
        verbose_name="التحويل",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="warehouse_transfer_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField(
        "تكلفة الوحدة المنقولة",
        max_digits=14,
        decimal_places=4,
        default=Decimal("0"),
    )
    # التشغيلة المنقولة (اختياري — افتراضيًا بأقدم صلاحية أولًا عند
    # النقل بين فرعين)؛ والسيريالات المنقولة (إلزامية لمنتج متتبع
    # بالسيريال عند النقل بين فرعين).
    batch = models.ForeignKey(
        "retail.ProductBatch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="warehouse_transfer_lines",
    )
    serial_numbers = models.JSONField(
        "أرقام السيريال المنقولة",
        default=list,
        blank=True,
    )
    # بند التحويل الأصلي الذي يعيده هذا البند (M-091): يسمح بإرجاع
    # جزئي متكرر دون الخلط بين بنود الصنف نفسه، ويُحسب منه المتبقي.
    reverses_line = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="بند التحويل المعكوس",
        related_name="reversal_lines",
    )
    # دليل كل شريحة FIFO: طبقتا المصدر والوجهة والكمية والتكلفة وتاريخ
    # المصدر. التحويل القديم بلا الدليل لا يعيد ترتيبًا غير قابل للإثبات.
    source_layer_dates = models.JSONField(
        "تواريخ طبقات المصدر المستهلكة",
        default=list,
        blank=True,
    )

    class Meta:
        verbose_name = "بند تحويل مخازن"
        verbose_name_plural = "بنود تحويلات المخازن"
        # كمية البند موجبة دائمًا — القيد في قاعدة البيانات نفسها فلا
        # تُحفظ مسودة (أو بند) بكمية صفر أو سالبة من أي مسار.
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="ck_wh_transfer_line_quantity_positive",
            ),
        ]

    def __str__(self):
        return f"{self.product.name} × {self.quantity}"
