"""نماذج المشتريات: أمر شراء، فاتورة شراء (استلام)، مرتجع مورّد، دفعة مورّد."""

from core.models import NumberedDocumentMixin
from retail.models import UnitFactorMixin
from retail.uom import BASE_QTY_Q

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

MONEY = {"max_digits": 14, "decimal_places": 2}


class PurchaseOrder(NumberedDocumentMixin, models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        APPROVED = "APPROVED", "معتمد"
        PARTIAL = "PARTIAL", "استلام جزئي"
        RECEIVED = "RECEIVED", "مستلم بالكامل"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="purchase_orders",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="purchase_orders",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="purchase_orders",
    )
    number = models.CharField("رقم الأمر", max_length=32, blank=True, default="")
    order_date = models.DateField("التاريخ")
    rfq = models.ForeignKey(
        "SupplierRFQ",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="طلب عرض الأسعار",
        related_name="purchase_orders",
    )
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة الأسعار",
        related_name="purchase_orders",
    )
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "أمر شراء"
        verbose_name_plural = "أوامر الشراء"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_purchasing_purchaseorder_company_number",
            ),
        ]
        ordering = ["-order_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name}"


class PurchaseOrderLine(UnitFactorMixin, models.Model):
    """بند أمر شراء — الكمية بوحدة الإدخال، وكل ما يمس المخزون بالأساسية.

    `quantity` و`received_quantity` و`unit_cost` كلها بوحدة البند (١٠ كراتين
    × ١٠٠ جنيه)، و`base_quantity()` / `base_received_quantity()` هما الكمية
    بالوحدة الأساسية (١٢٠ قطعة) التي بها تُقارن الكميات وتُحرَّك الطبقات.
    """

    order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        verbose_name="الأمر",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="purchase_order_lines",
    )
    quantity = models.DecimalField("الكمية المطلوبة", max_digits=14, decimal_places=3)
    received_quantity = models.DecimalField("الكمية المستلمة", max_digits=14, decimal_places=3, default=Decimal("0"))
    # الوحدة التي أُدخل بها البند ومعاملها وقت الإدخال (لقطة محفوظة) — مثل
    # فاتورة الشراء تمامًا: بند بلا وحدة (قديم) معامله ١ أي الوحدة الأساسية.
    unit = models.ForeignKey(
        "retail.UnitOfMeasure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الوحدة",
        related_name="+",
    )
    # فارغ = يُحسب من وحدة الصنف عند الحفظ ثم يبقى لقطة (UnitFactorMixin).
    unit_factor = models.DecimalField(
        "معامل الوحدة إلى الوحدة الأساسية", max_digits=18, decimal_places=6, null=True, blank=True, default=None
    )
    unit_cost = models.DecimalField("تكلفة الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند أمر شراء"
        verbose_name_plural = "بنود أوامر الشراء"

    def base_received_quantity(self) -> Decimal:
        """المستلم بالوحدة الأساسية = المستلم بوحدة البند × المعامل."""
        return (self.received_quantity * self.resolve_unit_factor()).quantize(BASE_QTY_Q, rounding=ROUND_HALF_UP)

    def to_order_unit(self, base_quantity) -> Decimal:
        """كمية أساسية ← وحدة البند (٣ منازل): التخزين دائمًا بوحدة البند."""
        factor = self.resolve_unit_factor() or Decimal("1")
        return (Decimal(str(base_quantity or 0)) / factor).quantize(BASE_QTY_Q, rounding=ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        super().save(*args, **kwargs)


class PurchaseInvoice(NumberedDocumentMixin, models.Model):
    """فاتورة شراء = مستند الاستلام: الترحيل يزيد المخزون ويثبت الذمم الدائنة.

    مقصود أن الفاتورة بلا طريقة دفع ولا خزينة: هي مستند استحقاق (ذمة
    دائنة للمورّد)، والسداد يتم بمستند مستقل ``SupplierPayment`` يصرف
    من خزينة محددة ويُقفل الذمة، والسلف بمستند ``SupplierAdvance``.
    ولا إضافات على مستوى الفاتورة أو البند: التكلفة الإضافية
    (نولون/جمارك) تُرسمل بمستند ``LandedCostDocument`` في ``procurement``،
    والفرق السعري مع المورّد يُعالج بمرتجع أو إشعار دائن.

    الاستثناء الوحيد: **خصم المورّد** على الفاتورة (``discount_amount``،
    قرار ١٨/١٢/٢٠٢٦، المرحلة الأولى). خصم تجاري لا نقدي: يخفّض قيمة
    البضاعة وأساس الضريبة معًا ويُنزل قيمة طبقة التكلفة بنصيب كل بند،
    ولا يفتح مسار دفع ثانٍ — الفاتورة تبقى مستند استحقاق والسداد
    بمستند الدفعة. الخصم النقدي/الشراء النقدي مرحلة تانية لم تُبنَ بعد.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    class PaymentMethod(models.TextChoices):
        CREDIT = "CREDIT", "آجل"
        CASH = "CASH", "نقدي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="purchase_invoices",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="purchase_invoices",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="purchase_invoices",
    )
    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أمر الشراء",
        related_name="invoices",
    )
    # إذن استلام بضاعة مرتبط (GRN): إن وُجد فالبضاعة استُلمت فعلًا
    # بإذن الاستلام — ترحيل الفاتورة عندها لا يستلم مخزونًا ثانيةً،
    # بل يُقفل حساب «بضاعة مستلمة لم تُفوتر» (2020) مقابل المورّد،
    # ويُرفض فوترة كمية أكبر من المستلمة بالإذن. وبلا إذن استلام
    # تبقى الفاتورة المباشرة كما هي: تستلم المخزون عند ترحيلها.
    goods_receipt = models.ForeignKey(
        "GoodsReceiptNote",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="إذن استلام البضاعة",
        related_name="invoices",
    )
    # مخزن الاستلام (اختياري): الفاتورة المباشرة (بلا إذن استلام) تستلم
    # البضاعة في هذا المخزن؛ بلا تحديد تُستلم في المخزن الافتراضي للفرع.
    # فاتورة إذن استلام لا تستلم شيئًا، فمخزنها يجب أن يطابق مخزن الإذن
    # أو يبقى فارغًا. بلا هذا الحقل كانت الشركة متعددة المخازن لا تقدر
    # أن تستلم شراءً في غير المخزن الافتراضي من الشاشة ولا من الـAPI.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مخزن الاستلام",
        related_name="purchase_invoices",
    )
    number = models.CharField("رقم الفاتورة", max_length=32, blank=True, default="")
    # رقم فاتورة المورّد كما كتبه هو (عمود «رقم الفاتورة» في شيت مشتريات
    # إقرار القيمة المضافة). رقم البرنامج (PI-…) رقمنا الداخلي، والبوابة
    # تطابق برقم المورّد، فبدونه يُرفع رقم لا يعرفه المورّد ولا المصلحة.
    supplier_invoice_number = models.CharField("رقم فاتورة المورّد", max_length=64, blank=True)
    invoice_date = models.DateField("التاريخ")
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة الأسعار",
        related_name="purchase_invoices",
    )
    # تاريخ الاستحقاق — من شرط سداد المورّد عند الإنشاء (قابل للتجاوز).
    due_date = models.DateField("تاريخ الاستحقاق", null=True, blank=True)
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    # خصم المورّد على الفاتورة (قرار ١٨/١٢/٢٠٢٦): خصم تجاري مستقل
    # يُخفّض قيمة البضاعة وأساس الضريبة معًا، ويُوزَّع على البنود نسبيًا
    # فتنزل معه قيمة طبقة التكلفة. لا مسار شراء نقدي هنا (مرحلة تانية):
    # الفاتورة مستند استحقاق، والسداد يبقى بمستند دفعة مستقل.
    discount_amount = models.DecimalField("خصم المورّد", **MONEY, default=Decimal("0"))
    discount_amount_fc = models.DecimalField("خصم المورّد (عملة أجنبية)", **MONEY, default=Decimal("0"))
    # شراء نقدي (قرار ٢٥/١٢/٢٠٢٦): تُسجَّل دفعة كاملة للمورّد في معاملة
    # ترحيل الفاتورة نفسها، فبدل مستندين يدويين (فاتورة آجلة ثم دفعة)
    # صار مستند واحد بتاريخ واحد وذمة تُقفل فورًا. الافتراضي آجل كما كان.
    payment_method = models.CharField(
        "طريقة الدفع", max_length=8, choices=PaymentMethod.choices, default=PaymentMethod.CREDIT
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة",
        related_name="cash_purchase_invoices",
    )
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    # عملة الفاتورة: فارغة = عملة الشركة الأساسية. بنود الفاتورة
    # تُدخل بعملة الفاتورة؛ الإجماليات أعلاه بالعملة الأساسية (ما تراه
    # الدفاتر والتقارير)، وإجماليات *_fc بالعملة الأصلية للعرض.
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="العملة",
        related_name="purchase_invoices",
    )
    exchange_rate = models.DecimalField("سعر الصرف", max_digits=14, decimal_places=6, default=Decimal("1"))
    subtotal_fc = models.DecimalField("الإجمالي قبل الضريبة (عملة أجنبية)", **MONEY, default=Decimal("0"))
    tax_total_fc = models.DecimalField("الضريبة (عملة أجنبية)", **MONEY, default=Decimal("0"))
    total_fc = models.DecimalField("الإجمالي (عملة أجنبية)", **MONEY, default=Decimal("0"))
    # خصم المنبع: نسبة على الصافي قبل الضريبة؛ يخفّض المستحق للمورّد
    # (2000) ويُثبت دائنًا على 2130 «ضريبة خصم منبع مستحقة».
    # نسبة خصم المنبع 0–100: −٣٪ كانت تُرحّل صفرًا بصمت، و١٥٠٪ تُرجع
    # رسالة عامة من قيد التوازن بدل خطأ على الحقل نفسه.
    wht_rate = models.DecimalField(
        "نسبة خصم المنبع %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )
    wht_amount = models.DecimalField("خصم المنبع", **MONEY, default=Decimal("0"))
    wht_amount_fc = models.DecimalField("خصم المنبع (عملة أجنبية)", **MONEY, default=Decimal("0"))
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="purchase_invoice",
    )
    # أصل ثابت مرتبط بالفاتورة (اقتناء أصل عبر فاتورة مورّد) — علاقة عادية
    # (FK) لا OneToOne: يجوز لأصل واحد أن ترتبط به عدة فواتير (مثلًا دفعة
    # أولى ثم دفعة أخيرة)، وفاتورة الأصل لا تستلم مخزونًا ولا تُرحّل على 1200.
    asset = models.ForeignKey(
        "assets.Asset",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الأصل الثابت",
        related_name="purchase_invoices",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "فاتورة شراء"
        verbose_name_plural = "فواتير الشراء"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_purchasing_purchaseinvoice_company_number",
            ),
            # نسبة خصم المنبع 0–100 على قاعدة البيانات أيضًا، لا على
            # المسار البرمجي وحده (لوحة الإدارة والاستيراد والسكربتات).
            models.CheckConstraint(
                condition=models.Q(wht_rate__gte=0) & models.Q(wht_rate__lte=100),
                name="ck_purchaseinvoice_wht_rate_range",
            ),
        ]
        ordering = ["-invoice_date", "-id"]
        indexes = [models.Index(fields=["company", "branch", "invoice_date"])]

    def __str__(self):
        return f"{self.number} — {self.supplier.name}"

    def clean(self):
        super().clean()
        # نفس سد فاتورة البيع: رقم بصيغة غير صيغة الترقيم (PI-أرقام بالأصفار)
        # يُرفض لأي كاتب يتجاوز المسلسل (لوحة الإدارة، الاستيراد، سكربت)،
        # وعلى المسودة وحدها — المستند القديم/المستورد يظل قابلًا للترحيل.
        if self.status == self.Status.DRAFT and (self.number or "").strip():
            from core.numbering import manual_number_problem

            problem = manual_number_problem("PI", self.number, "فاتورة الشراء")
            if problem is not None:
                raise ValidationError({"number": problem})


class PurchaseInvoiceLine(UnitFactorMixin, NumberedDocumentMixin, models.Model):
    invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.CASCADE,
        verbose_name="الفاتورة",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="purchase_invoice_lines",
    )
    purchase_order_line = models.ForeignKey(
        PurchaseOrderLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند أمر الشراء",
        related_name="invoice_lines",
    )
    # بند إذن الاستلام الذي يفوتره هذا البند (إلزامي عند ربط
    # الفاتورة بإذن استلام) — الكمية المفوترة تراكميًا على بند
    # الإذن لا تتجاوز كميته المستلمة أبدًا.
    goods_receipt_line = models.ForeignKey(
        "GoodsReceiptLine",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند إذن الاستلام",
        related_name="invoice_lines",
    )
    quantity = models.DecimalField("الكمية المستلمة", max_digits=14, decimal_places=3)
    # الوحدة التي أُدخل بها البند ومعاملها وقت الإدخال (لقطة محفوظة):
    # الكمية أعلاه بوحدة الإدخال (كرتونة)، و`base_quantity` هي كمية
    # المخزون بالوحدة الأساسية (قطعة) — الطبقات والتكلفة بها دائمًا.
    unit = models.ForeignKey(
        "retail.UnitOfMeasure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الوحدة",
        related_name="+",
    )
    # فارغ = يُحسب من وحدة الصنف عند الحفظ ثم يبقى لقطة (UnitFactorMixin).
    unit_factor = models.DecimalField(
        "معامل الوحدة إلى الوحدة الأساسية", max_digits=18, decimal_places=6, null=True, blank=True, default=None
    )
    unit_cost = models.DecimalField("تكلفة الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    # خصم البند (بعملة الفاتورة): يُطرح من قيمة البند قبل الضريبة، فلا
    # يُدفن في تكلفة الوحدة فتضيع نسبته من أساس الضريبة والتدقيق.
    discount_amount = models.DecimalField("خصم البند", **MONEY, default=Decimal("0"))
    # حصة البند من خصم الفاتورة بالعملة الأساسية — تُحفظ عند الترحيل
    # ليأخذ المرتجع وعكس الفاتورة نصيبهما منها بنسبة الكمية بلا بقية تقريب.
    doc_discount_share = models.DecimalField("حصة البند من خصم الفاتورة", **MONEY, default=Decimal("0"))
    # الكود الضريبي المرجعي للبند — يملأ النسبة المخزنة عند الإدخال،
    # لكن النسبة المخزنة تظل مصدر الحقيقة للتقارير والإقرار.
    tax_code = models.ForeignKey(
        "tax.TaxCode",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الكود الضريبي",
        related_name="purchase_invoice_lines",
    )
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))
    # الضريبة غير القابلة للاسترداد المطبَّقة فعليًا على المخزون عند
    # الترحيل (بالعملة الأساسية) والكمية التي وُزّعت عليها وقتها —
    # بفاتورة إذن استلام بعد بيع جزئي تُوزَّع على المتبقي فقط، فلا
    # يساوي نصيب وحدة المرتجع ضريبة الوحدة الأصلية. None = بند قديم
    # قبل الحفظ (يُرجع عندها للضريبة الأصلية للوحدة)، وصفر = لم
    # يُطبَّق شيء على مخزون (بيع كامل قبل الفاتورة/STD).
    nonrec_tax_applied_to_stock = models.DecimalField(
        "ضريبة غير قابلة مطبقة على المخزون", **MONEY, null=True, blank=True
    )
    nonrec_tax_applied_quantity = models.DecimalField(
        "كمية توزيع الضريبة غير القابلة", max_digits=14, decimal_places=3, null=True, blank=True
    )
    # فرق سعر الفاتورة عن تكلفة بند إذن الاستلام المرتبط، بالعملة
    # الأساسية وبإشارته كما رُحّل على 5100 عند ترحيل الفاتورة
    # (موجب = سعر الفاتورة أعلى). يُحفظ على البند نفسه حتى يعكس
    # مرتجع لاحق نصيبه بنسبة الكمية من 5100 لا من 4200/5200.
    # None = بند قديم قبل الحفظ (يُشتق عندها من بند الإذن المرتبط)،
    # وصفر = فاتورة مباشرة بلا إذن أو بلا فرق.
    price_variance = models.DecimalField("فرق سعر الشراء على 5100", **MONEY, null=True, blank=True)
    # التشغيلة المستلمة (لمنتج متتبع بالتشغيلة): رقمها + صلاحيتها —
    # تُنشأ/تُزاد عند ترحيل الفاتورة. والسيريالات المستلمة (لمنتج متتبع
    # بالسيريال): قائمة أرقام بعدد الكمية.
    batch_number = models.CharField("رقم التشغيلة المستلمة", max_length=64, blank=True)
    expiry_date = models.DateField("تاريخ صلاحية التشغيلة", null=True, blank=True)
    serial_numbers = models.JSONField("أرقام السيريال المستلمة", default=list, blank=True)

    class Meta:
        verbose_name = "بند فاتورة شراء"
        verbose_name_plural = "بنود فواتير الشراء"

    def base_unit_cost(self) -> Decimal:
        """تكلفة الوحدة الأساسية = سعر وحدة الإدخال ÷ المعامل (بلا تقريب مبكر)."""
        factor = self.resolve_unit_factor()
        return (self.unit_cost / factor) if factor else self.unit_cost

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.unit_cost - (self.discount_amount or Decimal("0"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        super().save(*args, **kwargs)


class PurchaseReturn(NumberedDocumentMixin, models.Model):
    """مرتجع مورّد — يخصم المخزون ويخفّض الذمم الدائنة."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="purchase_returns",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="purchase_returns",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="purchase_returns",
    )
    purchase_invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فاتورة الشراء",
        related_name="returns",
    )
    number = models.CharField("رقم المرتجع", max_length=32, blank=True, default="")
    return_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="purchase_return",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "مرتجع مورّد"
        verbose_name_plural = "مرتجعات الموردين"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_purchasing_purchasereturn_company_number",
            ),
        ]
        ordering = ["-return_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name}"


class PurchaseReturnLine(UnitFactorMixin, models.Model):
    purchase_return = models.ForeignKey(
        PurchaseReturn,
        on_delete=models.CASCADE,
        verbose_name="المرتجع",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="purchase_return_lines",
    )
    invoice_line = models.ForeignKey(
        PurchaseInvoiceLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند فاتورة الشراء",
        related_name="return_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    # الوحدة ومعاملها وقت الإدخال (لقطة محفوظة) — نفس منطق بند الفاتورة.
    unit = models.ForeignKey(
        "retail.UnitOfMeasure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الوحدة",
        related_name="+",
    )
    # فارغ = يُحسب من وحدة الصنف عند الحفظ ثم يبقى لقطة (UnitFactorMixin).
    unit_factor = models.DecimalField(
        "معامل الوحدة إلى الوحدة الأساسية", max_digits=18, decimal_places=6, null=True, blank=True, default=None
    )
    unit_cost = models.DecimalField("تكلفة الوحدة (سعر المورّد)", **MONEY)
    # نصيب الكمية المرتجعة من خصم بند الفاتورة الأصلية — محفوظ لا عابر:
    # الإجماليات وسحب المخزون والضريبة كلهم على هذا الأساس.
    discount_amount = models.DecimalField("خصم البند", **MONEY, default=Decimal("0"))
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))
    # التكلفة الفعلية المخصومة من المخزون (من محرك التكلفة).
    removed_cost = models.DecimalField("التكلفة المخصومة", **MONEY, default=Decimal("0"))
    removed_layers = models.JSONField(default=list, blank=True)
    # التشغيلة المرتجعة (افتراضيًا بأقدم صلاحية أولًا)؛ والسيريالات
    # المرتجعة (إلزامية لمنتج متتبع بالسيريال).
    batch = models.ForeignKey(
        "retail.ProductBatch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="purchase_return_lines",
    )
    serial_numbers = models.JSONField("أرقام السيريال المرتجعة", default=list, blank=True)

    class Meta:
        verbose_name = "بند مرتجع مورّد"
        verbose_name_plural = "بنود مرتجعات الموردين"

    def base_unit_cost(self) -> Decimal:
        """تكلفة الوحدة الأساسية = سعر وحدة الإدخال ÷ المعامل."""
        factor = self.resolve_unit_factor()
        return (self.unit_cost / factor) if factor else self.unit_cost

    def save(self, *args, **kwargs):
        self.line_total = (self.quantity * self.unit_cost - (self.discount_amount or Decimal("0"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        super().save(*args, **kwargs)


class SupplierPayment(NumberedDocumentMixin, models.Model):
    """دفعة لمورّد — صرف خزينة مقابل الذمم الدائنة (حساب 2000)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"

    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    reversal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="قيد العكس",
        related_name="reversed_supplier_payments",
    )

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="supplier_payments",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="supplier_payments",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="payments",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="supplier_payments",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="supplier_payment",
    )
    number = models.CharField("رقم الدفعة", max_length=32, blank=True, default="")
    payment_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    # جزء المستحق الأصلي بالأساسي الذي أُقفل فعلًا (يختلف عن النقد
    # المدفوع عند سداد فاتورة أجنبية بفرق عملة محقق). فارغ = amount.
    settled_base = models.DecimalField("المسدد من المستحق الأصلي", null=True, blank=True, **MONEY)
    # BUG-046: جزء القيمة الدفترية (بعد إعادة التقييم) الذي أُقفل فعلًا.
    # يساوي settled_base للفواتير المحلية، ويختلف عنه للفواتير الأجنبية
    # المعاد تقييمها (مثال: أصلي 50,000 ودفتري 55,000). كشف الشريك يخصم
    # هذه القيمة عند غياب رابط القيد، لا القيمة الأصلية.
    settled_carrying = models.DecimalField("المسدد من القيمة الدفترية", null=True, blank=True, **MONEY)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    # توزيع يدوي اختاره المستخدم: الباقي غير الموزَّع يبقى على حساب
    # المورّد (سلفة) عند الترحيل أيضًا — يُحفظ على المستند نفسه لا
    # يُستنتج من التخصيصات المخزَّنة.
    manual_allocations = models.BooleanField("توزيع يدوي", default=False)

    class Meta:
        verbose_name = "دفعة مورّد"
        verbose_name_plural = "مدفوعات الموردين"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_purchasing_supplierpayment_company_number",
            ),
        ]
        ordering = ["-payment_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name} ({self.amount})"


# ---------------------------------------------------------------------------
# الحزمة (ب): طلبات عروض أسعار الموردين (RFQ) + تخصيص مدفوعات الموردين
# على فواتير محددة.
# ---------------------------------------------------------------------------


class SupplierRFQ(NumberedDocumentMixin, models.Model):
    """طلب عرض أسعار (RFQ): احتياج شراء يُرسل لعدة موردين لمقارنة عروضهم."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SENT = "SENT", "مُرسل للموردين"
        QUOTED = "QUOTED", "وصلت عروض"
        AWARDED = "AWARDED", "تم الترسية"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="supplier_rfqs",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="supplier_rfqs",
    )
    number = models.CharField("رقم الطلب", max_length=32, blank=True, default="")
    title = models.CharField("العنوان", max_length=200)
    rfq_date = models.DateField("التاريخ")
    needed_by = models.DateField("مطلوب قبل", null=True, blank=True)
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "طلب عرض أسعار"
        verbose_name_plural = "طلبات عروض الأسعار"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_purchasing_supplierrfq_company_number",
            ),
        ]
        ordering = ["-rfq_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.title}"


class SupplierRFQLine(models.Model):
    rfq = models.ForeignKey(
        SupplierRFQ,
        on_delete=models.CASCADE,
        verbose_name="طلب العرض",
        related_name="lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="rfq_lines",
    )
    quantity = models.DecimalField("الكمية المطلوبة", max_digits=14, decimal_places=3)

    class Meta:
        verbose_name = "بند طلب عرض أسعار"
        verbose_name_plural = "بنود طلبات عروض الأسعار"

    def __str__(self):
        return f"{self.product.name} × {self.quantity}"


class SupplierQuote(models.Model):
    """عرض سعر مورّد واحد على طلب RFQ (سعر + مدة توريد + صلاحية)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SENT = "SENT", "مُرسل"
        DECLINED = "DECLINED", "مرفوض"
        AWARDED = "AWARDED", "فائز"

    rfq = models.ForeignKey(
        SupplierRFQ,
        on_delete=models.CASCADE,
        verbose_name="طلب العرض",
        related_name="quotes",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="quotes",
    )
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    delivery_days = models.PositiveIntegerField("مدة التوريد (أيام)", default=0)
    valid_until = models.DateField("صالح حتى", null=True, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "عرض سعر مورّد"
        verbose_name_plural = "عروض أسعار الموردين"
        unique_together = [("rfq", "supplier")]
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.rfq.number} — {self.supplier.name}"

    @property
    def total(self) -> Decimal:
        # السعر في بند العرض، والكمية في بند الطلب — لا quantity على بند العرض.
        return sum(
            (line.rfq_line.quantity * line.unit_price for line in self.lines.all()),
            Decimal("0"),
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class SupplierQuoteLine(models.Model):
    quote = models.ForeignKey(
        SupplierQuote,
        on_delete=models.CASCADE,
        verbose_name="العرض",
        related_name="lines",
    )
    rfq_line = models.ForeignKey(
        SupplierRFQLine,
        on_delete=models.PROTECT,
        verbose_name="بند الطلب",
        related_name="quote_lines",
    )
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)

    class Meta:
        verbose_name = "بند عرض سعر مورّد"
        verbose_name_plural = "بنود عروض أسعار الموردين"
        unique_together = [("quote", "rfq_line")]

    def __str__(self):
        return f"{self.rfq_line.product.name} — {self.unit_price}"


class PaymentAllocation(models.Model):
    """تخصيص مخزَّن: جزء من دفعة مورّد يسدد فاتورة شراء محددة.

    مجموع تخصيصات الدفعة الواحدة يجب أن يساوي مبلغ الدفعة تمامًا.
    الدفعات بلا تخصيصات (القديمة) تظل تُوزَّع FIFO للعرض فقط كما كانت.
    """

    payment = models.ForeignKey(
        SupplierPayment,
        on_delete=models.CASCADE,
        verbose_name="الدفعة",
        related_name="allocations",
    )
    invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.PROTECT,
        verbose_name="الفاتورة",
        related_name="payment_allocations",
    )
    amount = models.DecimalField("المبلغ المخصص", **MONEY)
    # سداد فاتورة أجنبية: المبلغ الأجنبي المسدد وجزء المستحق الأصلي
    # بالأساسي الذي أُقفل (amount هو النقد المدفوع بالأساسي).
    amount_fc = models.DecimalField("المبلغ الأجنبي المسدد", null=True, blank=True, **MONEY)
    settled_base = models.DecimalField("المسدد من المستحق الأصلي", null=True, blank=True, **MONEY)
    # القيمة الدفترية للجزء المسدد (بعد إعادة التقييم)؛ الفرق عن
    # settled_base هو نصيب التخصيص من فروق إعادة التقييم، ويُطرح من
    # الفرق التراكمي عند حساب القيمة الدفترية للمتبقي.
    carrying_settled = models.DecimalField("القيمة الدفترية المسددة", null=True, blank=True, **MONEY)

    class Meta:
        verbose_name = "تخصيص دفعة مورّد"
        verbose_name_plural = "تخصيصات مدفوعات الموردين"
        unique_together = [("payment", "invoice")]

    def __str__(self):
        return f"{self.payment.number} ← {self.invoice.number}: {self.amount}"


# ---------------------------------------------------------------------------
# إذن استلام بضاعة (GRN) + سياسة شراء لكل فرع
# ---------------------------------------------------------------------------


class GoodsReceiptNote(NumberedDocumentMixin, models.Model):
    """إذن استلام بضاعة مرتبط بأمر شراء — استلام فعلي قبل الفاتورة.

    الترحيل يستلم البضاعة في المخزون عبر محرك التكلفة ويُثبت قيمتها
    مدين 1200 / دائن 2020 «بضاعة مستلمة لم تُفوتر» — بلا ذمم مورّد
    (2000) حتى تصل الفاتورة. فاتورة مرتبطة بالإذن تُقفل 2020 مقابل
    المورّد ولا تستلم مخزونًا ثانيةً، ولا تفوتر أكثر من المستلم.
    الفاتورة المباشرة بلا إذن تبقى كما هي (تستلم عند ترحيلها) ولا
    تستطيع تجاوز المتبقي غير المستلم من أمر الشراء — فلا استلام
    مزدوج في أي مسار.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="goods_receipts",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="goods_receipts",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="goods_receipts",
    )
    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.PROTECT,
        verbose_name="أمر الشراء",
        related_name="goods_receipts",
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مخزن الاستلام",
        related_name="goods_receipts",
    )
    number = models.CharField("رقم إذن الاستلام", max_length=32, blank=True, default="")
    receipt_date = models.DateField("تاريخ الاستلام")
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المستلِم",
        related_name="goods_receipts_received",
    )
    received_by_name = models.CharField("اسم المستلِم", max_length=128, blank=True)
    status = models.CharField("الحالة", max_length=10, choices=Status.choices, default=Status.DRAFT)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="goods_receipt",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "إذن استلام بضاعة"
        verbose_name_plural = "أذونات استلام البضاعة"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_purchasing_goodsreceiptnote_company_number",
            ),
        ]
        ordering = ["-receipt_date", "-id"]

    def __str__(self):
        return f"{self.number} — أمر {self.purchase_order.number}"


class GoodsReceiptLine(UnitFactorMixin, NumberedDocumentMixin, models.Model):
    """بند إذن استلام — كميته بوحدة الإدخال، والمخزون بالوحدة الأساسية.

    الاستلام قد يكون بوحدة تخالف وحدة أمر الشراء (١٢٠ قطعة على أمر بـ١٠
    كراتين)؛ لذلك المقارنة مع «المتبقي» تكون بالوحدة الأساسية دائمًا.
    """

    goods_receipt = models.ForeignKey(
        GoodsReceiptNote,
        on_delete=models.CASCADE,
        verbose_name="إذن الاستلام",
        related_name="lines",
    )
    purchase_order_line = models.ForeignKey(
        PurchaseOrderLine,
        on_delete=models.PROTECT,
        verbose_name="بند أمر الشراء",
        related_name="goods_receipt_lines",
    )
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="goods_receipt_lines",
    )
    received_quantity = models.DecimalField("الكمية المستلمة", max_digits=14, decimal_places=3)
    # الوحدة التي أُدخل بها الاستلام ومعاملها وقت الإدخال (لقطة محفوظة).
    unit = models.ForeignKey(
        "retail.UnitOfMeasure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الوحدة",
        related_name="+",
    )
    # فارغ = يُحسب من وحدة الصنف عند الحفظ ثم يبقى لقطة (UnitFactorMixin).
    unit_factor = models.DecimalField(
        "معامل الوحدة إلى الوحدة الأساسية", max_digits=18, decimal_places=6, null=True, blank=True, default=None
    )
    # تكلفة الاستلام (افتراضيًا تكلفة بند أمر الشراء) — بوحدة الاستلام،
    # وتُعرض بها في المستند والطباعة.
    unit_cost = models.DecimalField("تكلفة الوحدة عند الاستلام", **MONEY)
    # لقطة تكلفة الوحدة **الأساسية** بدقة ٦ منازل: الاستلام قد يكون بوحدة
    # تخالف وحدة الأمر (١٠٠ للكرتونة يُستلم بالقطعة = ٨٫٣٣٣٣٣٣ للقطعة).
    # التقريب للقرش يكون على قيمة الاستلام لا على سعر الوحدة، وإلا صارت
    # ١٢٠ قطعة ٩٩٩٫٦٠ بدل ١٠٠٠٫٠٠ وتُركت فروق تتكرر مع كل استلام.
    base_cost = models.DecimalField(
        "تكلفة الوحدة الأساسية عند الاستلام", max_digits=18, decimal_places=6, null=True, blank=True, default=None
    )
    # المفوتر تراكميًا على هذا البند بفواتير مرحّلة مرتبطة بالإذن.
    invoiced_quantity = models.DecimalField(
        "الكمية المفوترة (تراكمي)", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    batch_number = models.CharField("رقم التشغيلة المستلمة", max_length=64, blank=True)
    expiry_date = models.DateField("تاريخ صلاحية التشغيلة", null=True, blank=True)
    serial_numbers = models.JSONField("أرقام السيريال المستلمة", default=list, blank=True)

    class Meta:
        verbose_name = "بند إذن استلام بضاعة"
        verbose_name_plural = "بنود أذونات استلام البضاعة"

    def base_quantity(self) -> Decimal:
        """كمية الاستلام بالوحدة الأساسية = المستلمة × المعامل.

        البند هنا اسم كميته `received_quantity` لا `quantity`، فالوراثة وحدها
        من الميكسين لا تكفي (كانت ستقرأ حقلًا غير موجود).
        """
        return (self.received_quantity * self.resolve_unit_factor()).quantize(BASE_QTY_Q, rounding=ROUND_HALF_UP)

    def base_unit_cost(self) -> Decimal:
        """تكلفة الوحدة الأساسية = سعر وحدة الإدخال ÷ المعامل (بلا تقريب مبكر).

        اللقطة المحفوظة بدقة ٦ منازل تُقدَّم على القسمة، فقيمة الاستلام تبقى
        مطابقة لقيمة بند الأمر بالقرش: ١٢٠ × ٨٫٣٣٣٣٣٣ = ١٠٠٠٫٠٠ لا ٩٩٩٫٦٠.
        """
        if self.base_cost is not None:
            return self.base_cost
        factor = self.resolve_unit_factor()
        return (self.unit_cost / factor) if factor else self.unit_cost

    @property
    def uninvoiced_quantity(self) -> Decimal:
        """المستلم غير المفوتر **بالوحدة الأساسية** (invoiced_quantity أساسية)."""
        return self.base_quantity() - self.invoiced_quantity

    def save(self, *args, **kwargs):
        # اللقطة تُحسب مرة عند الإنشاء: تغيير تكلفة الوحدة لاحقًا في شاشة
        # الاستلام لا يغيّر قيمة استلام سابق.
        if self.base_cost is None:
            factor = self.resolve_unit_factor() or Decimal("1")
            self.base_cost = (Decimal(str(self.unit_cost)) / factor).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )
        super().save(*args, **kwargs)


class BranchPurchasePolicy(models.Model):
    """سياسة شراء فرع: تفعيل/تعطيل الشراء + حصر الموردين المسموحين.

    لا سياسة للفرع = شراء غير مقيد (السلوك القديم). سياسة معطّلة
    ترفض إنشاء أوامر شراء وفواتير شراء للفرع؛ وقائمة موردين مسموحين
    غير فارغة ترفض أي مورّد خارجها. القائمة الفارغة = كل الموردين.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="branch_purchase_policies",
    )
    branch = models.OneToOneField(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="purchase_policy",
    )
    purchasing_enabled = models.BooleanField("الشراء مفعّل في هذا الفرع", default=True)
    allowed_suppliers = models.ManyToManyField(
        "partners.Supplier",
        blank=True,
        verbose_name="الموردون المسموحون (فارغ = الكل)",
        related_name="allowed_branch_policies",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        verbose_name = "سياسة شراء فرع"
        verbose_name_plural = "سياسات شراء الفروع"
        ordering = ["branch__name"]

    def __str__(self):
        state = "مفعّل" if self.purchasing_enabled else "معطّل"
        return f"سياسة شراء {self.branch.name}: {state}"


class SupplierAdvance(NumberedDocumentMixin, models.Model):
    """دفعة مقدمة لمورّد قبل الفاتورة — أصل 1190 لا ذمة سالبة.

    الصرف: مدين دفعات مقدمة للموردين (1190) / دائن الخزينة، ولا
    يمس الذمم الدائنة (2000). عند ترحيل فاتورة شراء للمورّد نفسه
    والفرع نفسه تُستهلك أقدم دفعة أولًا بقيد مدين 2000 / دائن 1190
    (SupplierAdvanceConsumption) جزئيًا أو كليًا.
    """

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوحة"
        PARTIALLY_CONSUMED = "PARTIALLY_CONSUMED", "مستهلكة جزئيًا"
        CONSUMED = "CONSUMED", "مستهلكة بالكامل"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="supplier_advances"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع", related_name="supplier_advances"
    )
    supplier = models.ForeignKey(
        "partners.Supplier", on_delete=models.PROTECT, verbose_name="المورّد", related_name="supplier_advances"
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="supplier_advances",
    )
    # حساب الدليل الذي يُرحَّل عليه هذا الطرف (الأصل/الخصم). فارغ =
    # جذر الشجرة (1190) كما كان قبل وجود الحقل، فلا يتغير أي سجل قديم.
    ledger_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الدليل",
        related_name="supplier_advance_ledger_accounts",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="supplier_advance",
    )
    # الدفعة التي وُلدت منها هذه السلفة (رصيد غير موزَّع): عكس الدفعة
    # يعكسها معه فلا تبقى سلفة قابلة للاستهلاك بفلوس رجعت.
    source_payment = models.ForeignKey(
        "purchasing.SupplierPayment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الدفعة المصدر",
        related_name="advances",
    )
    number = models.CharField("رقم الدفعة المقدمة", max_length=32)
    advance_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    consumed_amount = models.DecimalField("المستهلك على فواتير", default=Decimal("0"), **MONEY)
    status = models.CharField("الحالة", max_length=24, choices=Status.choices, default=Status.OPEN)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    # مفتاح عدم التكرار: ضغطة مزدوجة/إعادة إرسال بنفس المفتاح = دفعة واحدة.
    # القيد الفريد (company, key) هو الحارس الأخير أمام الطلبين المتوازيين.
    idempotency_key = models.CharField("مفتاح عدم التكرار", max_length=64, blank=True, default="")
    idempotency_payload_hash = models.CharField(max_length=64, blank=True, default="", editable=False)

    class Meta:
        verbose_name = "دفعة مقدمة لمورّد"
        verbose_name_plural = "الدفعات المقدمة للموردين"
        unique_together = [("company", "number")]
        ordering = ["-advance_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "idempotency_key"),
                condition=~models.Q(idempotency_key=""),
                name="uq_supplier_advance_idempotency_key",
            )
        ]

    def __str__(self):
        return f"{self.number} — {self.amount}"

    @property
    def remaining_amount(self):
        return self.amount - self.consumed_amount


class SupplierAdvanceConsumption(models.Model):
    """استهلاك دفعة مقدمة على فاتورة شراء: مدين 2000 / دائن 1190."""

    advance = models.ForeignKey(
        SupplierAdvance, on_delete=models.PROTECT, verbose_name="الدفعة المقدمة", related_name="consumptions"
    )
    invoice = models.ForeignKey(
        PurchaseInvoice, on_delete=models.PROTECT, verbose_name="فاتورة الشراء", related_name="advance_consumptions"
    )
    amount = models.DecimalField("المبلغ", **MONEY)
    # فاتورة أجنبية: المبلغ الأجنبي المقابل للاستهلاك والقيمة الدفترية
    # للجزء المسدد. بهما ينقص رصيد 2000 الأجنبي مع الاستهلاك، ويخرج
    # نصيب الجزء المسدد من فروق إعادة التقييم. فاتورة أساسية: فارغة.
    settled_fc = models.DecimalField("المبلغ الأجنبي المسدد", null=True, blank=True, **MONEY)
    settled_base = models.DecimalField("المسدد من المستحق الأصلي", null=True, blank=True, **MONEY)
    carrying_settled = models.DecimalField("القيمة الدفترية المسددة", null=True, blank=True, **MONEY)
    consumption_date = models.DateField("تاريخ الاستهلاك")
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="supplier_advance_consumption",
    )
    reversed = models.BooleanField("معكوس", default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "استهلاك دفعة مقدمة لمورّد"
        verbose_name_plural = "استهلاكات الدفعات المقدمة للموردين"
        ordering = ["-consumption_date", "-id"]

    def __str__(self):
        return f"{self.advance.number} ← {self.invoice.number}: {self.amount}"


class SupplierExchange(NumberedDocumentMixin, models.Model):
    """تبديل مورّد — مرتجع شراء + فاتورة البديل، والفرق وحده على حساب المورّد.

    نفس شكل تبديل العميل (retail.ProductExchange): يُرحّل **مرتجع شراء
    حقيقيًا** على فاتورة الشراء الأصلية (البضاعة تخرج للمورّد بطبقة
    تكلفتها) و**فاتورة شراء حقيقية** للبديل (البضاعة تدخل بطبقتها)،
    والفرق بين المستندين وحده يبقى على حساب المورّد — لا مصروف جديد
    ولا تكلفة مكرّرة.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="supplier_exchanges",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="supplier_exchanges",
    )
    supplier = models.ForeignKey(
        "partners.Supplier",
        on_delete=models.PROTECT,
        verbose_name="المورّد",
        related_name="supplier_exchanges",
    )
    purchase_invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.PROTECT,
        verbose_name="فاتورة الشراء الأصلية",
        related_name="exchanges",
    )
    number = models.CharField("رقم التبديل", max_length=32, blank=True, default="")
    exchange_date = models.DateField("التاريخ")
    status = models.CharField("الحالة", max_length=10, choices=Status.choices, default=Status.DRAFT)
    returned_subtotal = models.DecimalField("إجمالي المرتجع قبل الضريبة", **MONEY, default=Decimal("0"))
    returned_tax_total = models.DecimalField("ضريبة المرتجع", **MONEY, default=Decimal("0"))
    returned_total = models.DecimalField("إجمالي المرتجع", **MONEY, default=Decimal("0"))
    replacement_subtotal = models.DecimalField("إجمالي البديل قبل الضريبة", **MONEY, default=Decimal("0"))
    replacement_tax_total = models.DecimalField("ضريبة البديل", **MONEY, default=Decimal("0"))
    replacement_total = models.DecimalField("إجمالي البديل", **MONEY, default=Decimal("0"))
    # الفرق = البديل − المرتجع. موجب: مستحق للمورّد علينا. سالب: رصيد لنا.
    difference = models.DecimalField("فرق السعر", **MONEY, default=Decimal("0"))
    purchase_return = models.OneToOneField(
        "purchasing.PurchaseReturn",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مرتجع المستند",
        related_name="supplier_exchange",
    )
    replacement_invoice = models.OneToOneField(
        PurchaseInvoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فاتورة البديل",
        related_name="source_exchange",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأه",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تبديل مورّد"
        verbose_name_plural = "تبديلات الموردين"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_purchasing_supplierexchange_company_number",
            ),
        ]
        ordering = ["-exchange_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.supplier.name}"


class SupplierExchangeLine(UnitFactorMixin, models.Model):
    """بند تبديل مورّد: صنف يرجع للمورّد أو صنف بديل يدخل المخزن."""

    class Side(models.TextChoices):
        RETURNED = "RETURNED", "صنف مُرتجع للمورّد"
        REPLACEMENT = "REPLACEMENT", "صنف بديل وارد"

    exchange = models.ForeignKey(
        SupplierExchange,
        on_delete=models.CASCADE,
        verbose_name="التبديل",
        related_name="lines",
    )
    side = models.CharField("الطرف", max_length=12, choices=Side.choices)
    product = models.ForeignKey(
        "retail.Product",
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="supplier_exchange_lines",
    )
    invoice_line = models.ForeignKey(
        PurchaseInvoiceLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند فاتورة الشراء الأصلية",
        related_name="exchange_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit = models.ForeignKey(
        "retail.UnitOfMeasure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الوحدة",
        related_name="+",
    )
    unit_factor = models.DecimalField("معامل الوحدة", max_digits=14, decimal_places=6, default=Decimal("1"))
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))

    @property
    def unit_cost(self):
        """الشراء يسمّي سعر البند «تكلفة الوحدة» — نفس القيمة لحساب الإجماليات."""
        return self.unit_price

    class Meta:
        verbose_name = "بند تبديل مورّد"
        verbose_name_plural = "بنود تبديل الموردين"

    def save(self, *args, **kwargs):
        gross = self.quantity * self.unit_price
        self.line_total = Decimal(gross).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        super().save(*args, **kwargs)
