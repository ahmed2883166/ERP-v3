"""استيراد وتصدير: الشحنة، بنودها، بنود التكلفة، الاعتماد المستندي، البيان الجمركي، والبيع.

قواعد هذا الموديول:

- الشحنة مستند مرقّم (``NumberedDocumentMixin``): المسودة بلا رقم، والرقم
  يُمنح لحظة الاستلام عبر عدّاد ``core.numbering``.
- **التكلفة الواقعة (Landed Cost)**: قيمة البضاعة بالعملة الأجنبية محوَّلة
  بسعر صرف الشحنة + بنود التكلفة (شحن/تأمين/رسوم ميناء/نقل داخلي/أخرى)
  + الرسم الجمركي المستحق من البيان الجمركي. تُوزَّع التكاليف على البنود
  بنسبة قيمة البند (أو بالكمية إن اختارت الشحنة ذلك)، فيخرج لكل بند
  «تكلفة الوحدة الواقعة» التي يدخل بها المخزون.
- **الاعتماد المستندي أداة متابعة بنكية بلا قيود**: قيده الحقيقي وقت
  السداد الفعلي، لا وقت فتحه — فلا يُرحّل هذا الموديول شيئًا عنه.
- **البيان الجمركي**: الرسم المستحق يُرسمل داخل تكلفة الشحنة، وضريبة
  القيمة المضافة على الاستيراد تُقيَّد مدينة على حساب الضريبة (مدخلات)،
  والفرق بين الرسم المستحق والمدفوع فعليًا يُرحّل على حساب فروقات
  التسوية الضريبية (5990). البيان يُنشأ قبل استلام الشحنة، لأن الجمارك
  تسبق الإفراج عنها.
- كل الحسابات تُقرأ بأكوادها من دليل الشركة (``get_account`` /
  ``get_or_create_account``) — لا إنشاء حسابات ولا تعديل في شجرة العميل.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from core.models import NumberedDocumentMixin

MONEY = {"max_digits": 16, "decimal_places": 2}
QTY = {"max_digits": 14, "decimal_places": 3}
UNIT_COST = {"max_digits": 18, "decimal_places": 4}
RATE = {"max_digits": 18, "decimal_places": 6}

CENT = Decimal("0.01")
UNIT4 = Decimal("0.0001")
QTY_STEP = Decimal("0.001")


def money(value) -> Decimal:
    """مبلغ بالقرش — تقريب تجاري واحد في كل الموديول."""
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def qty(value) -> Decimal:
    """كمية بثلاث خانات — الكميات تُخزَّن ٣ خانات، فلا تُقرَّب للقرش.

    تمرير الكمية على ``money`` كان يقرأ ٠٫٠٠٤ صفرًا و٠٫٠٠٥ قرشًا: بند
    بكمية دون القرش إما يُرفض «لا كمية متبقية» أو يُستلم بكمية أكبر من
    المتبقي (٠٫٠٠٦ من ٠٫٠٠٥ يمرّ لأن ٠٫٠١ ليس أكبر من ٠٫٠١).
    """
    return Decimal(value or 0).quantize(QTY_STEP, rounding=ROUND_HALF_UP)


class Shipment(NumberedDocumentMixin, models.Model):
    """شحنة استيراد/تصدير: من المورّد الخارجي إلى المخزن."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        IN_TRANSIT = "IN_TRANSIT", "في الطريق"
        ARRIVED = "ARRIVED", "وصلت"
        CLEARED = "CLEARED", "خلصت جمارك"
        CLOSED = "CLOSED", "مقفولة"
        CANCELLED = "CANCELLED", "ملغاة"

    class Direction(models.TextChoices):
        IMPORT = "IMPORT", "استيراد"
        EXPORT = "EXPORT", "تصدير"

    class AllocationMethod(models.TextChoices):
        VALUE = "VALUE", "بنسبة قيمة البند"
        QUANTITY = "QUANTITY", "بالكمية"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="trade_shipments"
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="trade_shipments",
    )
    number = models.CharField("رقم الشحنة", max_length=32, blank=True, default="")
    direction = models.CharField("الاتجاه", max_length=8, choices=Direction.choices, default=Direction.IMPORT)
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المورّد",
        related_name="trade_shipments",
    )
    # عميل التصدير (بند ٣٥): شحنة التصدير تبيع لعميل خارجي، فذمتها في
    # 1100 وأعمار العملاء لا في ذمة مورّد. شحنة الاستيراد لا عميل لها.
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عميل التصدير",
        related_name="trade_shipments",
    )
    reference = models.CharField("مرجع الشحنة", max_length=120, blank=True)
    origin_country = models.CharField("بلد المنشأ", max_length=80, blank=True)
    arrival_port = models.CharField("ميناء الوصول", max_length=80, blank=True)
    bill_of_lading_no = models.CharField("رقم البوليصة", max_length=64, blank=True)
    shipping_date = models.DateField("تاريخ الشحن", null=True, blank=True)
    arrival_date = models.DateField("تاريخ الوصول", null=True, blank=True)
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عملة الشراء",
        related_name="trade_shipments",
    )
    exchange_rate = models.DecimalField("سعر الصرف", **RATE, default=Decimal("1"))
    allocation_method = models.CharField(
        "طريقة توزيع التكلفة",
        max_length=8,
        choices=AllocationMethod.choices,
        default=AllocationMethod.VALUE,
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مخزن الاستلام",
        related_name="trade_shipments",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("ملاحظات", blank=True)
    # أثر الاستلام: لا استلام ثانٍ لشحنة استُلمت، والقيد يُعكس لا يُعاد.
    received_at = models.DateTimeField("تاريخ الاستلام", null=True, blank=True)
    # قيود الاستلام المرحّلة، واحد لكل استلام (بند ٣٨): الشحنة قد تُستلم على
    # دفعات فيكون لها أكثر من قيد استلام — وعكس الاستلام يعكسها كلها.
    receipt_entry_ids = models.JSONField("قيود الاستلام", default=list, blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="استلمها",
        related_name="received_trade_shipments",
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد الاستلام",
        related_name="trade_shipment",
    )
    # ---- مسار التصدير (بند ٣٥) ----
    # التسليم/الصرف هو اللحظة التي تخرج فيها البضاعة من مخزننا إلى العميل
    # الخارجي: حركة مخزون حقيقية بتكلفتها الفعلية (لا بالتكلفة الواقعة
    # المحسوبة للاستيراد)، وقيد تكلفة مبيعات، واستحقاق تكاليف التصدير.
    delivered_at = models.DateTimeField("تاريخ التسليم/الصرف", null=True, blank=True)
    delivered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سلّمها",
        related_name="delivered_trade_shipments",
    )
    delivery_journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد التسليم",
        related_name="trade_shipment_delivery",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="created_trade_shipments",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "شحنة استيراد/تصدير"
        verbose_name_plural = "شحنات الاستيراد والتصدير"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="uq_foreigntrade_shipment_company_number",
            ),
            models.CheckConstraint(condition=Q(exchange_rate__gt=0), name="ck_trade_shipment_rate_positive"),
            models.CheckConstraint(
                condition=Q(shipping_date__isnull=True)
                | Q(arrival_date__isnull=True)
                | Q(arrival_date__gte=models.F("shipping_date")),
                name="ck_trade_shipment_dates",
            ),
        ]

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        if self.supplier_id and self.supplier.company_id != self.company_id:
            raise ValidationError({"supplier": "المورّد يجب أن يتبع نفس الشركة."})
        if self.customer_id and self.customer.company_id != self.company_id:
            raise ValidationError({"customer": "عميل التصدير يجب أن يتبع نفس الشركة."})
        if self.direction == self.Direction.EXPORT and self.customer_id is None:
            raise ValidationError({"customer": "شحنة التصدير تحتاج عميل تصدير — الذمة تُفتح على العميل."})
        if self.direction == self.Direction.IMPORT and self.customer_id is not None:
            raise ValidationError({"customer": "شحنة الاستيراد بلا عميل تصدير — الذمة على المورّد."})
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                raise ValidationError({"warehouse": "المخزن يجب أن يتبع نفس الشركة."})
            if self.branch_id and self.warehouse.branch_id != self.branch_id:
                raise ValidationError({"warehouse": "المخزن يجب أن يكون في فرع الشحنة."})
        if self.exchange_rate is not None and self.exchange_rate <= 0:
            raise ValidationError({"exchange_rate": "سعر الصرف يجب أن يكون أكبر من صفر."})

    # ---- أساس التكلفة المرحّلة آخر مرة (M-043) ----
    # المبالغ تحت محسوبة من البنود، فلو تغيّر بند بعد الاستلام بيتغيّر الرقم
    # بلا قيد. الأعمدة دي بتحفظ اللي **اترحّل فعلًا**، والفرق بينه وبين
    # الحالي هو اللي بيترحّل قيد تعديل قيمة — لا الرقم كله مرة تانية.
    posted_goods_value = models.DecimalField("قيمة البضاعة المرحّلة", **MONEY, default=Decimal("0"))
    posted_costs_total = models.DecimalField("بنود التكلفة المرحّلة", **MONEY, default=Decimal("0"))
    posted_customs_duty = models.DecimalField("الرسم الجمركي المرحّل", **MONEY, default=Decimal("0"))

    # ---- مبالغ الشحنة (محسوبة، لا مخزَّنة: لا رقم قديم يخالف بنوده) ----

    @property
    def goods_value(self) -> Decimal:
        """قيمة البضاعة بالجنيه بسعر صرف الشحنة."""
        return money(sum((line.line_total_egp for line in self.lines.all()), Decimal("0")))

    @property
    def costs_total(self) -> Decimal:
        """بنود التكلفة المضافة (شحن/تأمين/رسوم ميناء/نقل داخلي/أخرى)."""
        return money(sum((cost.amount for cost in self.costs.all()), Decimal("0")))

    @property
    def customs_duty(self) -> Decimal:
        """الرسم الجمركي المستحق من البيان الجمركي (صفر بلا بيان)."""
        declaration = getattr(self, "customs_declaration", None)
        return money(declaration.duty_amount) if declaration is not None else Decimal("0")

    @property
    def landed_total(self) -> Decimal:
        return money(self.goods_value + self.costs_total + self.customs_duty)

    @property
    def total_quantity(self) -> Decimal:
        return sum((line.quantity for line in self.lines.all()), Decimal("0"))

    def __str__(self):
        return f"{self.display_number} — {self.reference or self.arrival_port or 'شحنة'}"


class ShipmentLine(models.Model):
    """بند شحنة: صنف من المخزون بكمية وسعر وحدة بالعملة الأجنبية."""

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, verbose_name="الشحنة", related_name="lines")
    product = models.ForeignKey(
        "retail.Product", on_delete=models.PROTECT, verbose_name="الصنف", related_name="trade_shipment_lines"
    )
    description = models.CharField("الوصف", max_length=200, blank=True)
    quantity = models.DecimalField("الكمية", **QTY, default=Decimal("0"))
    unit_price = models.DecimalField("سعر الوحدة (عملة الشحنة)", **MONEY, default=Decimal("0"))
    # محسوبة من الكمية × السعر × سعر الصرف — تُحدَّث عند الحفظ وعند التوزيع.
    line_total_fc = models.DecimalField("قيمة البند (عملة الشحنة)", **MONEY, default=Decimal("0"))
    line_total_egp = models.DecimalField("قيمة البند (بالجنيه)", **MONEY, default=Decimal("0"))
    allocated_cost = models.DecimalField("التكلفة الموزعة", **MONEY, default=Decimal("0"))
    landed_unit_cost = models.DecimalField("تكلفة الوحدة الواقعة", **UNIT_COST, default=Decimal("0"))
    landed_total = models.DecimalField("إجمالي تكلفة البند", **MONEY, default=Decimal("0"))
    # التكلفة الواقعة المرحّلة للبند وقت الاستلام/آخر تعديل قيمة (M-043):
    # الفرق عنها هو ما يُرحَّل، ويُقسَّم بين المخزون وتكلفة المبيعات بنسبة
    # الكمية المباعة من البند.
    posted_landed_total = models.DecimalField("التكلفة الواقعة المرحّلة", **MONEY, default=Decimal("0"))
    # بيانات التشغيلة: تُدخل على البند للأصناف المتتبعة بالتشغيلة فيتولّد
    # رصيد التشغيلة عند الاستلام. قبلها كان الاستلام يُرفض كله لوجود صنف
    # متتبّع، لأن البند لا يحمل رقم تشغيلة ولا تاريخ صلاحية.
    # أرقام السيريال لبند الصنف المتتبع بالسيريال (بند ٣٧): بلا هذا الحقل
    # كان استلام شحنة فيها صنف متتبّع بالسيريال مرفوضًا دائمًا («استلمها
    # بإذن استلام يحمل السيريالات») — أي أن الشحنة لا تُستلم أبدًا.
    serial_numbers = models.JSONField("أرقام السيريال", default=list, blank=True)
    # المستلَم فعلًا من البند (بند ٣٨): الشحنة تُستلم على دفعات — 40 من 100
    # ثم الباقي — وكل استلام يقيّد نصيبه من البضاعة والتكاليف. قبل هذا
    # الحقل كان طلب الاستلام الجزئي يُتجاهل صامتًا وتُستلم الكمية كاملة.
    received_quantity = models.DecimalField("المستلَم", **QTY, default=Decimal("0"))
    # كمية وقيمة ما خرج فعلًا من هذا البند بتسليم التصدير: التكلفة الفعلية
    # من طبقات المخزون (لا التكلفة الواقعة المحسوبة للاستيراد)، وهي أساس
    # ربحية شحنة التصدير وتكلفة مبيعاتها.
    delivered_quantity = models.DecimalField("الكمية المسلَّمة (تصدير)", **QTY, default=Decimal("0"))
    delivered_cost_total = models.DecimalField("تكلفة المسلَّم الفعلية", **MONEY, default=Decimal("0"))
    batch_number = models.CharField("رقم التشغيلة", max_length=64, blank=True)
    production_date = models.DateField("تاريخ الإنتاج", null=True, blank=True)
    expiry_date = models.DateField("تاريخ الصلاحية", null=True, blank=True)

    class Meta:
        verbose_name = "بند شحنة"
        verbose_name_plural = "بنود الشحنة"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="ck_trade_line_quantity_positive"),
            models.CheckConstraint(condition=Q(unit_price__gte=0), name="ck_trade_line_price_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if self.shipment_id and self.product_id and self.product.company_id != self.shipment.company_id:
            raise ValidationError({"product": "الصنف يجب أن يتبع نفس شركة الشحنة."})
        if self.quantity is not None and self.quantity <= 0:
            raise ValidationError({"quantity": "كمية البند يجب أن تكون أكبر من صفر."})
        if self.unit_price is not None and self.unit_price < 0:
            raise ValidationError({"unit_price": "سعر الوحدة لا يكون سالبًا."})
        # صلاحية قبل الإنتاج تاريخ مستحيل: تشغيلة تنتهي قبل أن تُنتج كانت
        # تمرّ إلى الأرصدة وتقارير الصلاحية بلا اعتراض.
        if self.production_date and self.expiry_date and self.production_date > self.expiry_date:
            raise ValidationError({"expiry_date": "تاريخ الصلاحية لا يكون قبل تاريخ الإنتاج."})

    @property
    def is_batch_tracked(self) -> bool:
        """البند لصنف متتبّع بالتشغيلة (يحتاج رقم تشغيلة وتاريخ صلاحية)."""
        return bool(self.product_id) and self.product.tracking_mode == "BATCH"

    def recalculate(self, *, save=True):
        """قيمة البند بالعملة الأجنبية وبالجنيه بسعر صرف الشحنة."""
        rate = self.shipment.exchange_rate or Decimal("1")
        self.line_total_fc = money(self.quantity * self.unit_price)
        self.line_total_egp = money(self.line_total_fc * rate)
        if save:
            self.save(update_fields=["line_total_fc", "line_total_egp"])
        return self.line_total_egp

    # فاتورة بيع ملغاة/مرفوضة/معكوسة لم تُخرج بضاعة ولا تُنقص المخزون، فلا
    # تحجز كمية: بقاؤها محسوبة «مباعًا» كان يقفل كمية الشحنة للأبد — شحنة
    # ١٠٠ وفاتورة ٤٠ أُلغيت تبقى «٦٠ متبقيًا» بلا طريق لإصدار فاتورة للـ٤٠.
    # الحالات من ``retail.SalesInvoice.Status`` ومسجّلة كنصوص لتفادي دورة
    # استيراد بين الموديولين.
    DEAD_SALE_INVOICE_STATUSES = ("CANCELLED", "REJECTED", "REVERSED")
    POSTED_SALE_INVOICE_STATUS = "POSTED"

    def _live_sales(self):
        """سطور بيع فواتيرها حيّة (غير ملغاة/مرفوضة/معكوسة)."""
        return [
            sale
            for sale in self.sales.select_related("sale__invoice")
            if sale.sale.invoice.status not in self.DEAD_SALE_INVOICE_STATUSES
        ]

    @property
    def sold_quantity(self) -> Decimal:
        """المباع فعلًا: فواتير مرحّلة فقط (المسودة محجوزة لا مباعة)."""
        return sum(
            (
                sale.quantity
                for sale in self._live_sales()
                if sale.sale.invoice.status == self.POSTED_SALE_INVOICE_STATUS
            ),
            Decimal("0"),
        )

    @property
    def reserved_quantity(self) -> Decimal:
        """كمية محجوزة بفاتورة حيّة لم تُرحّل بعد (مسودة/بانتظار الاعتماد/معتمدة)."""
        return sum(
            (
                sale.quantity
                for sale in self._live_sales()
                if sale.sale.invoice.status != self.POSTED_SALE_INVOICE_STATUS
            ),
            Decimal("0"),
        )

    @property
    def returned_quantity(self) -> Decimal:
        """كميات المرتجعات المرحّلة على فواتير هذا البند — موزَّعة نسبيًا.

        المرتجع يُسجَّل على الفاتورة لا على بند الشحنة، والصنف الواحد قد يكون
        على أكثر من بند شحنة دُمجت بنودها في سطر فاتورة واحد. لذلك يُوزَّع كل
        مرتجع على بنود الشحنة بنسبة الكمية المباعة من كل بند: مرتجع ١٠ على
        بندين بيع منهما ٣٠ و٢٠ يعطي ٦ و٤ — لا ١٠ لكل بند (تحرير مرتين).
        والباقي من التقريب على آخر بند، فيساوي مجموع الأنصبة المرتجعَ بالضبط.
        """
        from accounting.services import journal_entry_is_effective
        from retail.models import SalesReturn

        total = Decimal("0")
        for sale in self._live_sales():
            invoice = sale.sale.invoice
            if invoice.status != self.POSTED_SALE_INVOICE_STATUS:
                continue
            siblings = list(
                ShipmentSaleLine.objects.filter(sale_id=sale.sale_id, shipment_line__product_id=self.product_id)
                .order_by("shipment_line_id")
                .values_list("shipment_line_id", "quantity")
            )
            sold_total = sum((quantity for _line_id, quantity in siblings), Decimal("0"))
            if sold_total <= 0:
                continue
            returned = sum(
                (
                    line.quantity
                    for ret in invoice.returns.all()
                    if ret.status == SalesReturn.Status.POSTED and journal_entry_is_effective(ret.journal_entry)
                    for line in ret.lines.all()
                    if line.product_id == self.product_id
                ),
                Decimal("0"),
            )
            if returned <= 0:
                continue
            remaining = returned
            for index, (line_id, quantity) in enumerate(siblings):
                share = (
                    (returned * quantity / sold_total).quantize(QTY_STEP, rounding=ROUND_HALF_UP)
                    if index < len(siblings) - 1
                    else remaining
                )
                remaining -= share
                if line_id == self.pk:
                    # نصيب البند لا يزيد عن كميته المباعة في هذا البيع.
                    total += min(share, sale.quantity)
        return total

    @property
    def remaining_quantity(self) -> Decimal:
        """المتاح لفاتورة جديدة: الكمية − (المباع − المرتجع) − المحجوز.

        المرتجع المرحّل يعيد الكمية للشحنة، فبلا خصمه تبقى الكمية المرتجعة
        محجوزة للأبد: فاتورة ٥٠ من شحنة ١٠٠ ومرتجع ١٠ تبقى «٥٠ متبقيًا».
        """
        return self.quantity - (self.sold_quantity - self.returned_quantity) - self.reserved_quantity

    def __str__(self):
        return f"{self.product_id and self.product.name} × {self.quantity}"


class ShipmentCost(models.Model):
    """بند تكلفة إضافية على الشحنة (بالجنيه) يدخل التكلفة الواقعة."""

    class Kind(models.TextChoices):
        FREIGHT = "FREIGHT", "شحن دولي"
        INSURANCE = "INSURANCE", "تأمين"
        CUSTOMS = "CUSTOMS", "رسوم جمركية"
        PORT = "PORT", "رسوم ميناء"
        INLAND = "INLAND", "نقل داخلي"
        OTHER = "OTHER", "أخرى"

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, verbose_name="الشحنة", related_name="costs")
    kind = models.CharField("نوع التكلفة", max_length=12, choices=Kind.choices, default=Kind.FREIGHT)
    amount = models.DecimalField("المبلغ (بالجنيه)", **MONEY, default=Decimal("0"))
    reference = models.CharField("مرجع المستند", max_length=120, blank=True)
    note = models.CharField("ملاحظة", max_length=200, blank=True)

    class Meta:
        verbose_name = "بند تكلفة شحنة"
        verbose_name_plural = "بنود تكلفة الشحنة"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gte=0), name="ck_trade_cost_amount_nonnegative"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.amount}"


class LetterOfCredit(models.Model):
    """اعتماد مستندي — متابعة بنكية بلا قيود محاسبية (قيده وقت السداد)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        OPEN = "OPEN", "مفتوح"
        AMENDED = "AMENDED", "معدّل"
        SETTLED = "SETTLED", "مسدّد"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="letters_of_credit"
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="letters_of_credit",
    )
    number = models.CharField("رقم الاعتماد", max_length=64)
    bank_name = models.CharField("البنك", max_length=120)
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المورّد",
        related_name="letters_of_credit",
    )
    shipment = models.ForeignKey(
        Shipment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الشحنة",
        related_name="letters_of_credit",
    )
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="letters_of_credit",
    )
    amount = models.DecimalField("المبلغ", **MONEY, default=Decimal("0"))
    open_date = models.DateField("تاريخ الفتح", null=True, blank=True)
    expiry_date = models.DateField("تاريخ الانتهاء", null=True, blank=True)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField("ملاحظات", blank=True)
    # ---- الهامش والبنك (بند ٣٦) ----
    # فتح الاعتماد ينقل نقدًا حقيقيًا من البنك إلى حساب الهامش، والتصفية
    # تقفل الهامش على المورد/البنك. الحسابان من ربط الحسابات في إعدادات
    # الشركة (هامش الاعتماد) ومن الخزينة (البنك) — لا كود محفور.
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب البنك",
        related_name="letters_of_credit",
    )
    margin_amount = models.DecimalField("الهامش المحجوز (بالجنيه)", **MONEY, default=Decimal("0"))
    margin_used = models.DecimalField("الهامش المستخدم", **MONEY, default=Decimal("0"))
    opened_at = models.DateTimeField("تاريخ الفتح الفعلي", null=True, blank=True)
    open_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد فتح الاعتماد (الهامش)",
        related_name="trade_lc_opened",
    )
    settled_at = models.DateTimeField("تاريخ التصفية", null=True, blank=True)
    closed_at = models.DateTimeField("تاريخ الإلغاء/الإقفال", null=True, blank=True)
    close_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد رد الهامش",
        related_name="trade_lc_closed",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="created_letters_of_credit",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "اعتماد مستندي"
        verbose_name_plural = "الاعتمادات المستندية"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="uq_trade_lc_company_number"),
            models.CheckConstraint(condition=Q(amount__gte=0), name="ck_trade_lc_amount_nonnegative"),
            models.CheckConstraint(
                condition=Q(open_date__isnull=True)
                | Q(expiry_date__isnull=True)
                | Q(expiry_date__gte=models.F("open_date")),
                name="ck_trade_lc_dates",
            ),
        ]

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        if self.supplier_id and self.supplier.company_id != self.company_id:
            raise ValidationError({"supplier": "المورّد يجب أن يتبع نفس الشركة."})
        if self.shipment_id and self.shipment.company_id != self.company_id:
            raise ValidationError({"shipment": "الشحنة يجب أن تتبع نفس الشركة."})
        if not (self.number or "").strip():
            raise ValidationError({"number": "رقم الاعتماد مطلوب."})
        if self.treasury_account_id and self.treasury_account.company_id != self.company_id:
            raise ValidationError({"treasury_account": "حساب البنك يجب أن يتبع نفس الشركة."})

    @property
    def margin_balance(self) -> Decimal:
        """الهامش المتبقي القابل للاستخدام في التصفية."""
        return money((self.margin_amount or 0) - (self.margin_used or 0))

    def __str__(self):
        return f"{self.number} — {self.bank_name}"


class CustomsDeclaration(models.Model):
    """بيان جمركي لشحنة: الرسم المستحق والمدفوع وضريبة الاستيراد.

    يُنشأ قبل الاستلام: الرسم المستحق يُرسمل داخل تكلفة الشحنة،
    والضريبة تُقيَّد مدينة على حساب الضريبة، والمدفوع فعلًا يُقيَّد
    نقدًا (رسم + ضريبة)، والباقي غير المدفوع فقط يبقى التزامًا.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"

    shipment = models.OneToOneField(
        Shipment, on_delete=models.CASCADE, verbose_name="الشحنة", related_name="customs_declaration"
    )
    declaration_no = models.CharField("رقم البيان", max_length=64, blank=True)
    customs_office = models.CharField("المكتب الجمركي", max_length=120, blank=True)
    declaration_date = models.DateField("تاريخ البيان", null=True, blank=True)
    declared_value = models.DecimalField("القيمة المصرّح بها", **MONEY, default=Decimal("0"))
    duty_amount = models.DecimalField("الرسم الجمركي المستحق", **MONEY, default=Decimal("0"))
    vat_amount = models.DecimalField("ضريبة القيمة المضافة على الاستيراد", **MONEY, default=Decimal("0"))
    paid_duty = models.DecimalField("الرسم المدفوع", **MONEY, default=Decimal("0"))
    paid_vat = models.DecimalField("الضريبة المدفوعة", **MONEY, default=Decimal("0"))
    # الحساب الذي سُدد منه البيان فعلًا (صندوق أو بنك). إلزامي عند الترحيل
    # إن كان هناك مدفوع: المدفوع نقدًا لا يُقيَّد على حساب مخمَّن.
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حساب السداد",
        related_name="customs_declarations",
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.DRAFT)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد البيان",
        related_name="trade_customs_declaration",
    )
    posted_at = models.DateTimeField("تاريخ الترحيل", null=True, blank=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="رحّله",
        related_name="posted_trade_customs",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "بيان جمركي"
        verbose_name_plural = "البيانات الجمركية"
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(duty_amount__gte=0) & Q(vat_amount__gte=0) & Q(paid_duty__gte=0) & Q(paid_vat__gte=0),
                name="ck_trade_customs_amounts_nonnegative",
            ),
        ]

    @property
    def duty_difference(self) -> Decimal:
        """الفرق بين الرسم المستحق والمدفوع: موجب = مستحق إضافي، سالب = زيادة مدفوعة."""
        return money(self.duty_amount - self.paid_duty)

    def __str__(self):
        return f"بيان {self.declaration_no or self.shipment_id}"


class ShipmentSale(models.Model):
    """فاتورة بيع صادرة من شحنة — ربط يخدم ربحية الشحنة وتكلفة المبيعات."""

    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, verbose_name="الشحنة", related_name="sales")
    invoice = models.OneToOneField(
        "retail.SalesInvoice",
        on_delete=models.PROTECT,
        verbose_name="فاتورة البيع",
        related_name="trade_sale",
    )
    # مخزن الشحنة: الفاتورة تُصرف من نفس المخزن الذي استُلمت فيه، وإلا صُرفت
    # من المخزون العام (بلا مخزن) واختلف رصيد المخزن عن أصل الشحنة.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مخزن الشحنة",
        related_name="trade_sales",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="created_trade_sales",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "بيع من شحنة"
        verbose_name_plural = "مبيعات الشحنات"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.shipment_id} → {self.invoice_id}"


class ShipmentSaleLine(models.Model):
    """لقطة تكلفة الكمية المباعة من بند الشحنة (بتكلفتها الواقعة وقت البيع)."""

    sale = models.ForeignKey(ShipmentSale, on_delete=models.CASCADE, verbose_name="البيع", related_name="lines")
    shipment_line = models.ForeignKey(
        ShipmentLine, on_delete=models.PROTECT, verbose_name="بند الشحنة", related_name="sales"
    )
    quantity = models.DecimalField("الكمية المباعة", **QTY, default=Decimal("0"))
    landed_unit_cost = models.DecimalField("تكلفة الوحدة الواقعة", **UNIT_COST, default=Decimal("0"))
    cost_total = models.DecimalField("تكلفة المبيعات", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند بيع من شحنة"
        verbose_name_plural = "بنود البيع من الشحنة"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="ck_trade_sale_line_quantity_positive"),
        ]

    def __str__(self):
        return f"{self.shipment_line_id} × {self.quantity}"


class ShipmentSupplierPayment(models.Model):
    """سداد لمورّد أجنبي على شحنة استيراد — بفرق عملة محقق.

    الاستلام يقيّد الذمة (2000) بقيمة البضاعة بسعر صرف الشحنة. السداد يقع
    بسعر يومه، والفرق بين السعرين فرق عملة محقق (5710 خسارة / 4710 ربح) في
    قيد السداد نفسه — لا يُدفن في المخزون ولا يُترك في الذمة.
    """

    shipment = models.ForeignKey(
        Shipment,
        on_delete=models.PROTECT,
        verbose_name="الشحنة",
        related_name="supplier_payments",
    )
    amount_fc = models.DecimalField("المبلغ بالعملة الأجنبية", **MONEY)
    rate = models.DecimalField("سعر الصرف عند السداد", **RATE)
    amount_base = models.DecimalField("المبلغ المدفوع بالعملة المحلية", **MONEY)
    # لقطة القيمة الدفترية للجزء المسدد وقت السداد (FT-2): الذمة قد
    # تكون أُعيد تقييمها بسعر إقفال قبل السداد، فيُقفل السداد قيمتها
    # الدفترية لا قيمتها بسعر الشحنة، ونصيبها من فرق إعادة التقييم
    # (carrying_settled − settled_base_original) يخرج معها ويُنقل من
    # غير المحقق (5720/4720) إلى المحقق (5710/4710). فارغة للسدادات
    # القديمة قبل إعادة تقييم الشحنات — نصيبها صفر كما كان.
    carrying_settled = models.DecimalField("القيمة الدفترية المسددة", **MONEY, null=True, blank=True)
    settled_base_original = models.DecimalField("نصيب السداد من الذمة الأصلية", **MONEY, null=True, blank=True)
    # السداد قد يقع عبر اعتماد مستندي: الربط يجعل تصفية الاعتماد مستندًا
    # واحدًا (هامش + بنك) لا سدادين متوازيين.
    letter_of_credit = models.ForeignKey(
        LetterOfCredit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الاعتماد المستندي",
        related_name="supplier_payments",
    )
    payment_date = models.DateField("تاريخ السداد")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب السداد",
        related_name="trade_supplier_payments",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="trade_supplier_payments",
    )
    # مقدمة/شيك مورّد صُرف على الحساب (SupplierPayment بلا تخصيص فواتير)
    # ثم يُحتسب سدادًا لشحنة: القيد موجود أصلًا في دفعة المورّد، فهذا
    # السطر يربطها بالشحنة **بلا قيد جديد** ويُنقص متبقيها. بلا الربط
    # كانت المقدمة تُقفل 2000 في الدفتر ويبقى متبقي الشحنة كاملًا،
    # فيُقبل سداد ثانٍ = سداد مزدوج فعلي (بند ١ حرج في تقرير الخارجي).
    # علاقة متعدد-إلى-واحد لا فردية: المقدمة الأكبر من الشحنة تُطبَّق
    # جزئيًا هنا ويُطبَّق فائضها على شحنة تالية (بند ٢٦ ديسمبر العالي ١)،
    # والقيد الفريد أدناه يمنع تطبيقين لنفس الدفعة على الشحنة نفسها.
    supplier_payment = models.ForeignKey(
        "purchasing.SupplierPayment",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="دفعة المورّد المطبَّقة",
        related_name="applied_shipment_settlements",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="trade_supplier_payments",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "سداد مورد أجنبي"
        verbose_name_plural = "سداد الموردين الأجانب"
        ordering = ["-payment_date", "-pk"]
        constraints = [
            models.CheckConstraint(condition=Q(amount_fc__gt=0), name="ck_trade_supplier_payment_amount_positive"),
            models.CheckConstraint(condition=Q(rate__gt=0), name="ck_trade_supplier_payment_rate_positive"),
            models.UniqueConstraint(
                fields=["supplier_payment", "shipment"],
                name="uq_trade_supplier_payment_per_shipment",
            ),
        ]

    def __str__(self):
        return f"{self.shipment_id} — {self.amount_fc}"


class AccruedCostSettlement(NumberedDocumentMixin, models.Model):
    """مستند سداد مستحقات التكاليف (2120) من خزينة حقيقية — بند ٤٠.

    استلام الشحنة يقيّد بنود التكلفة (شحن/تأمين/رسوم/نقل داخلي) دائنًا على
    حساب المصروفات المستحقة 2120، ثم كان الرصيد يبقى بلا أي مستند يقفله:
    لا صرف نقدي ولا إثبات سداد للمخلص أو شركة الشحن. هذا المستند يقفل
    الجزء المسدَّد فعلًا عبر حركة خزينة حقيقية، مربوطًا بالشحنة و/أو
    البيان الجمركي و/أو شركة الشحن (المورّد) التي تُسدَّد.
    """

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="trade_accrued_settlements"
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="trade_accrued_settlements",
    )
    number = models.CharField("رقم المستند", max_length=32, blank=True, default="")
    settlement_date = models.DateField("تاريخ السداد")
    amount = models.DecimalField("المبلغ المسدَّد", **MONEY, default=Decimal("0"))
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب السداد",
        related_name="trade_accrued_settlements",
    )
    shipment = models.ForeignKey(
        Shipment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الشحنة",
        related_name="accrued_settlements",
    )
    customs_declaration = models.ForeignKey(
        CustomsDeclaration,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="البيان الجمركي",
        related_name="accrued_settlements",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="شركة الشحن/المورّد المسدَّد له",
        related_name="trade_accrued_settlements",
    )
    cost_kind = models.CharField(
        "نوع التكلفة المسدَّدة",
        max_length=12,
        choices=ShipmentCost.Kind.choices,
        blank=True,
        default="",
    )
    notes = models.TextField("ملاحظات", blank=True)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="trade_accrued_settlements",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
        related_name="created_trade_accrued_settlements",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "سداد مستحقات تكاليف شحنة"
        verbose_name_plural = "سداد مستحقات تكاليف الشحنات"
        ordering = ["-settlement_date", "-pk"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_trade_accrued_settlement_amount_positive"),
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="uq_trade_accrued_settlement_company_number",
            ),
        ]

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        if self.shipment_id and self.shipment.company_id != self.company_id:
            raise ValidationError({"shipment": "الشحنة يجب أن تتبع نفس الشركة."})
        if self.customs_declaration_id and self.customs_declaration.shipment.company_id != self.company_id:
            raise ValidationError({"customs_declaration": "البيان الجمركي يجب أن يتبع نفس الشركة."})
        if self.supplier_id and self.supplier.company_id != self.company_id:
            raise ValidationError({"supplier": "المورّد يجب أن يتبع نفس الشركة."})

    def __str__(self):
        return f"سداد تكاليف {self.display_number} — {self.amount}"
