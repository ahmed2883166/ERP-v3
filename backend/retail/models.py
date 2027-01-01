"""نماذج التجزئة: تصنيف، منتج، مخزون، فاتورة مبيعات وبنودها."""

from core.models import NumberedDocumentMixin

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from core.clock import today as clock_today

MONEY = {"max_digits": 14, "decimal_places": 2}


class Category(models.Model):
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="retail_categories",
    )
    name = models.CharField("الاسم", max_length=128)
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="التصنيف الأب",
        related_name="children",
    )
    description = models.TextField("الوصف", blank=True)
    # حسابات الفئة في دليل الحسابات — المنتج يرثها ويستطيع مخالفتها،
    # ومسارات الترحيل تحل: منتج > فئة > افتراضي الشركة (retail.accounts).
    # فارغة = الافتراضي بالكود (1200 مخزون / 5000 تكلفة مبيعات / 4000 إيراد).
    inventory_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب المخزون",
        related_name="retail_categories_inventory",
    )
    cogs_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب تكلفة المبيعات",
        related_name="retail_categories_cogs",
    )
    revenue_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الإيراد",
        related_name="retail_categories_revenue",
    )

    class Meta:
        verbose_name = "تصنيف"
        verbose_name_plural = "التصنيفات"
        unique_together = [("company", "name")]
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.parent_id and self.parent.company_id != self.company_id:
            raise ValidationError({"parent": "التصنيف الأب لا يتبع الشركة."})
        for field in ("inventory_account", "cogs_account", "revenue_account"):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})


class UnitFactorMixin(models.Model):
    """معامل الوحدة لقطة تُحسب في مكان واحد — الموديل نفسه.

    القاعدة: أي سطر مستند (بيع/شراء/مرتجع) يحمل `unit` و`unit_factor`.
    المعامل يُحسب عند الحفظ فقط إن كان فارغًا أو تغيّرت الوحدة، ثم يبقى
    لقطة لا تتغيّر مع تغيّر معامل الصنف لاحقًا. الحساب هنا لا في
    السيريالايزر، فأي مسار — API، استيراد، ORM مباشر — يطلع بنفس النتيجة.
    """

    class Meta:
        abstract = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._loaded_unit_id = self.unit_id

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._loaded_unit_id = instance.unit_id
        return instance

    def resolve_unit_factor(self) -> Decimal:
        """المعامل المحفوظ، أو يُحسب من وحدة الصنف إن لم يُحفظ بعد."""
        if self.unit_factor is not None:
            return self.unit_factor
        if not self.unit_id:
            return Decimal("1")
        from .uom import factor_to_base

        return factor_to_base(self.product, self.unit)

    def base_quantity(self) -> Decimal:
        """كمية المخزون بالوحدة الأساسية = الكمية بوحدة الإدخال × المعامل."""
        return (self.quantity * self.resolve_unit_factor()).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        # لقطة: تُحسب عند الإنشاء أو عند تغيير الوحدة فقط، لا مع كل حفظ
        # (وإلا غيّر تعديل معامل الصنف مستندًا قديمًا عند أول حفظ لاحق).
        if self.unit_factor is None or self.unit_id != getattr(self, "_loaded_unit_id", None):
            self.unit_factor = self.resolve_unit_factor()
        self._loaded_unit_id = self.unit_id
        super().save(*args, **kwargs)


class UnitOfMeasure(models.Model):
    """وحدة قياس للشركة (كرتونة، قطعة، كيلو، متر…) — شاشة «وحدات القياس».

    الوحدة الأساسية للصنف واحدة، وكل الأرصدة وطبقات التكلفة والتقييم
    تُحفظ بها؛ والوحدات البديلة تُعرَّف على الصنف بمعامل تحويل
    (الكرتونة = ١٢ قطعة) في `ProductUnit`.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="units_of_measure",
    )
    name = models.CharField("الاسم", max_length=64)
    is_active = models.BooleanField("نشط", default=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "وحدة قياس"
        verbose_name_plural = "وحدات القياس"
        unique_together = [("company", "name")]
        ordering = ["name"]

    def clean(self):
        super().clean()
        if not (self.name or "").strip():
            raise ValidationError({"name": "اسم الوحدة مطلوب."})

    def save(self, *args, **kwargs):
        self.name = (self.name or "").strip()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ProductUnit(models.Model):
    """وحدة بديلة للصنف بمعامل تحويل إلى وحدته الأساسية.

    factor = كم وحدة أساسية في وحدة واحدة من هذه الوحدة
    (الكرتونة بمعامل ١٢ = ١٢ قطعة). الكمية في المخزون والتكلفة
    تُحسب دائمًا: الكمية بوحدة الإدخال × المعامل.
    الأسعار اختيارية: فارغة = تُشتق من سعر الوحدة الأساسية × المعامل
    في الواجهة، والبند يحفظ سعره ومعامله وقت الإدخال.
    """

    product = models.ForeignKey(
        "Product",
        on_delete=models.CASCADE,
        verbose_name="الصنف",
        related_name="units",
    )
    unit = models.ForeignKey(
        UnitOfMeasure,
        on_delete=models.PROTECT,
        verbose_name="الوحدة",
        related_name="product_units",
    )
    factor = models.DecimalField(
        "المعامل (كم وحدة أساسية في هذه الوحدة)",
        max_digits=18,
        decimal_places=6,
        validators=[MinValueValidator(Decimal("0.000001"))],
    )
    purchase_price = models.DecimalField(
        "سعر الشراء", **MONEY, null=True, blank=True, validators=[MinValueValidator(Decimal("0"))]
    )
    sale_price = models.DecimalField(
        "سعر البيع", **MONEY, null=True, blank=True, validators=[MinValueValidator(Decimal("0"))]
    )
    barcode = models.CharField("باركود الوحدة", max_length=64, null=True, blank=True)
    is_active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "وحدة بديلة للصنف"
        verbose_name_plural = "وحدات الصنف البديلة"
        unique_together = [("product", "unit")]
        ordering = ["product", "factor"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(factor__gt=0),
                name="ck_product_unit_factor_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.factor is not None and self.factor <= 0:
            raise ValidationError({"factor": "المعامل يجب أن يكون أكبر من صفر."})
        if self.unit_id and self.product_id and self.unit.company_id != self.product.company_id:
            raise ValidationError({"unit": "الوحدة يجب أن تتبع نفس شركة الصنف."})

    def __str__(self):
        return f"{self.product.name} — {self.unit.name} × {self.factor}"


class Product(models.Model):
    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="products",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="التصنيف",
        related_name="products",
    )
    name = models.CharField("الاسم", max_length=200)
    sku = models.CharField("كود الصنف", max_length=64)
    barcode = models.CharField("الباركود", max_length=64, null=True, blank=True)
    unit = models.CharField("الوحدة", max_length=32, default="قطعة")
    # الوحدة الأساسية للصنف: كل أرصدة المخزون وطبقات التكلفة والتقييم
    # تُحفظ بها. فارغة = تُقرأ الوحدة النصية `unit` أعلاه كما هي، فلا
    # يتغيّر شيء في الأصناف القديمة. الوحدات البديلة في ProductUnit.
    base_unit = models.ForeignKey(
        "UnitOfMeasure",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الوحدة الأساسية",
        related_name="base_products",
    )
    # الأسعار غير سالبة: full_clean يرفضها في أي مسار كتابة، والقيد في
    # قاعدة البيانات يمنع حتى الكتابة المباشرة (استيراد/سكربت/إصلاح يدوي).
    purchase_price = models.DecimalField(
        "سعر الشراء", **MONEY, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))]
    )
    sale_price = models.DecimalField(
        "سعر البيع", **MONEY, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))]
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    # الكود الضريبي للصنف: مصدر النسبة. النسبة المخزنة تبقى عمود الحساب
    # (تقارير/قيود) وتُملأ من الكود عند الحفظ، فلا نسب حرة بلا مرجع.
    tax_code = models.ForeignKey(
        "tax.TaxCode",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الكود الضريبي",
        related_name="products",
    )
    # طريقة تقييم المخزون (جرد مستمر): فارغة = طريقة الشركة الافتراضية.
    cost_method = models.CharField(
        "طريقة التقييم",
        max_length=8,
        null=True,
        blank=True,
        choices=[
            ("FIFO", "الوارد أولًا يُصرف أولًا (FIFO)"),
            ("AVG", "المتوسط المرجح المتحرك"),
            ("STD", "التكلفة المعيارية"),
        ],
    )
    # التكلفة المعيارية الثابتة (لطريقة STD)؛ صفر = سعر الشراء.
    standard_cost = models.DecimalField(
        "التكلفة المعيارية", **MONEY, default=Decimal("0"), validators=[MinValueValidator(Decimal("0"))]
    )
    # متوسط التكلفة/الطبقات مُقدَّر بسعر الشراء لرصيد لم تُهيَّأ تكلفته
    # التاريخية — علامة للمحاسب لا سلوك حسابي جديد.
    cost_estimated = models.BooleanField("تكلفة مقدَّرة (سعر شراء بديل)", default=False)
    reorder_level = models.DecimalField("حد إعادة الطلب", max_digits=14, decimal_places=3, default=Decimal("0"))
    # منتج خدمة: يُفوتر كإيراد بلا مخزون ولا تكلفة بضاعة عند ترحيل
    # فاتورة المبيعات (الخامات الفعلية تُصرف من أمر الشغل نفسه).
    # صورة الصنف (اختيارية): تظهر في سطر فاتورة البيع وكارت الصنف.
    # FileField لا ImageField — التحقق من بايتات الصورة في مسار الرفع
    # نفسه (retail/views.py) بلا Pillow، مثل شعار الشركة.
    image = models.FileField("صورة الصنف", upload_to="product-images/", blank=True)
    is_service = models.BooleanField("منتج خدمة (بلا مخزون)", default=False)

    class ScheduleGoodsType(models.IntegerChoices):
        """عمود «نوع سلع الجدول» في شيت إقرار القيمة المضافة (0/1/2).

        القيم من قائمة التحقق داخل ملف المصلحة نفسه: 0 لا يوجد، 1 جدول
        أول، 2 جدول ثاني. الصنف العادي 0، ولا يغيّر شيئًا في حساب الضريبة
        (النسبة على البند تبقى مصدر الحقيقة) — الحقل للتصدير وحده.
        """

        NONE = 0, "لا يوجد"
        FIRST = 1, "جدول أول"
        SECOND = 2, "جدول ثاني"

    schedule_goods_type = models.PositiveSmallIntegerField(
        "نوع سلع الجدول (إقرار الضريبة)",
        choices=ScheduleGoodsType.choices,
        default=ScheduleGoodsType.NONE,
    )
    is_active = models.BooleanField("نشط", default=True)
    # تجاوز حسابات الفئة لهذا الصنف وحده. فارغ = يرث حساب الفئة،
    # وفارغ في الفئة كذلك = الافتراضي بالكود (1200/5000/4000).
    inventory_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب المخزون (تجاوز الفئة)",
        related_name="products_inventory",
    )
    cogs_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب تكلفة المبيعات (تجاوز الفئة)",
        related_name="products_cogs",
    )
    revenue_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الإيراد (تجاوز الفئة)",
        related_name="products_revenue",
    )

    # تتبع المخزون: بلا تتبع / تشغيلة (Batch) / سيريال (Serial).
    # - تشغيلة: كل استلام يُسجَّل برقم تشغيلة + تاريخ صلاحية، والصرف
    #   بأقدم صلاحية أولًا، ويُرفض بيع تشغيلة منتهية.
    # - سيريال: كل وحدة لها رقم سيريال فريد وحالة (متاح/مباع/مرتجع).
    class TrackingMode(models.TextChoices):
        NONE = "NONE", "بلا تتبع"
        BATCH = "BATCH", "تتبع بالتشغيلة (Batch)"
        SERIAL = "SERIAL", "تتبع بالسيريال (Serial)"

    tracking_mode = models.CharField(
        "وضع التتبع",
        max_length=8,
        choices=TrackingMode.choices,
        default=TrackingMode.NONE,
    )

    class Meta:
        verbose_name = "منتج"
        verbose_name_plural = "المنتجات"
        unique_together = [("company", "sku")]
        ordering = ["name"]
        constraints = [
            # الباركود فريد داخل الشركة لا على مستوى النظام: القيد العام
            # كان يمنع شركتين من استخدام نفس الباركود، ورسالة التعارض
            # تكشف وجود منتج في شركة أخرى.
            models.UniqueConstraint(
                fields=["company", "barcode"],
                condition=models.Q(barcode__isnull=False),
                name="uq_product_barcode_company",
            ),
            # السعر غير سالب على مستوى البيانات: التحقق في السيريالايزر
            # وحده لا يحمي مسار الاستيراد أو أي كتابة خدمية مباشرة.
            models.CheckConstraint(
                condition=models.Q(purchase_price__gte=0),
                name="ck_product_purchase_price_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(sale_price__gte=0),
                name="ck_product_sale_price_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(standard_cost__gte=0),
                name="ck_product_standard_cost_non_negative",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.sku})"

    def clean(self):
        super().clean()
        if self.category_id and self.category.company_id != self.company_id:
            raise ValidationError({"category": "التصنيف لا يتبع الشركة."})
        for field in ("inventory_account", "cogs_account", "revenue_account"):
            account = getattr(self, field, None)
            if account and account.company_id != self.company_id:
                raise ValidationError({field: "الحساب يجب أن يتبع نفس الشركة."})
        # نسبة الضريبة يُورثها كل بند فاتورة من الصنف، فسالبها يخصم ضريبة
        # من 2100. المسلسل يفحصها، و`full_clean()` هنا يغطي المسارات التي
        # تتجاوزه (الاستيراد، الإدارة، أي كتابة خدمية) — بند ٢/١٣.
        from core.validation import line_tax_rate_error

        tax_error = line_tax_rate_error(self.tax_rate)
        if tax_error:
            raise ValidationError({"tax_rate": tax_error})


class StandardCostPeriod(models.Model):
    """فترة تكلفة معيارية مؤرخة لصنف — سعر المعيار في تاريخه.

    التكلفة المعيارية كانت حقلًا واحدًا على الصنف، فقراءة تاريخ ماضٍ
    تأخذ سعر اليوم: تغيير المعيار اليوم يعيد تقييم تقارير السنة الماضية
    بلا قيد ولا إشعار (بند ٢٠٦). كل سعر معياري يُسجّل فترة (من/إلى)،
    والقراءة بتاريخ الحركة تختار الفترة السارية فيه.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="standard_cost_periods",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        verbose_name="الصنف",
        related_name="standard_cost_periods",
    )
    unit_cost = models.DecimalField("التكلفة المعيارية", max_digits=14, decimal_places=4)
    effective_from = models.DateField("سارية من")
    effective_to = models.DateField("سارية حتى", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "فترة تكلفة معيارية"
        verbose_name_plural = "فترات التكلفة المعيارية"
        ordering = ("-effective_from",)
        constraints = [
            models.CheckConstraint(
                condition=models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=models.F("effective_from")),
                name="ck_retail_standard_cost_dates",
            ),
            models.UniqueConstraint(
                fields=["product", "effective_from"],
                name="uq_retail_standard_cost_period",
            ),
        ]

    def __str__(self):
        return f"{self.product.name} — {self.unit_cost} من {self.effective_from}"


class Stock(models.Model):
    """رصيد منتج في مخزن — صف واحد لكل (فرع، مخزن، منتج).

    المخزن فارغ (NULL) = رصيد قديم قبل المخازن، أو فرع لم يُنشأ مخزنه
    الافتراضي بعد؛ محرك التكلفة يحلّ المفقود إلى المخزن الافتراضي
    للفرع، فيستمر كل مسار قديم بلا تغيير.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="stock",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="stock",
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="المخزن",
        related_name="stock_rows",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        verbose_name="المنتج",
        related_name="stock",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3, default=Decimal("0"))
    # متوسط التكلفة المرجح المتحرك لهذا المخزن (لطريقة AVG) — يُعاد حسابه عند كل استلام.
    average_cost = models.DecimalField("متوسط التكلفة", max_digits=14, decimal_places=4, default=Decimal("0"))
    # L-040: القيمة الدفترية للصف بالعملة الوظيفية — ثابتة تساوي مجموع ما
    # رُحّل فعليًا على حساب المخزون لهذا الصف (زيادة بالاستلام، نقص بالصرف)،
    # فيُصفّى فرق تقريب المتوسط عند نفاد الكمية بدقة لا بتقدير.
    book_value = models.DecimalField("القيمة الدفترية", max_digits=16, decimal_places=2, default=Decimal("0"))
    # متوسط صفر قد يكون صحيحًا (تخفيض NRV كامل) أو غير مهيأ (رصيد
    # قديم بلا متوسط فيُقيَّم بسعر الشراء) — العلم يفرّق بينهما.
    average_cost_initialized = models.BooleanField("متوسط التكلفة مهيأ", default=False)

    class Meta:
        verbose_name = "مخزون"
        verbose_name_plural = "المخزون"
        # صف واحد فقط لكل (فرع، مخزن، منتج). القيدان الجزئيان بدل
        # unique_together: Postgres يعتبر كل NULL مختلفًا، فكان
        # (فرع، منتج، مخزن NULL) يقبل صفين متطابقين — و`_get_stock`
        # بـget_or_create كان يولّدهما في سباق، ثم يرمي أي `.get()`
        # بعدها MultipleObjectsReturned.
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "warehouse", "product"],
                condition=models.Q(warehouse__isnull=False),
                name="uniq_stock_branch_warehouse_product",
            ),
            models.UniqueConstraint(
                fields=["branch", "product"],
                condition=models.Q(warehouse__isnull=True),
                name="uniq_stock_branch_product_no_warehouse",
            ),
        ]
        ordering = ["product__name"]
        indexes = [models.Index(fields=["company", "branch", "product"])]

    def __str__(self):
        return f"{self.product.name} @ {self.branch.name}: {self.quantity}"


class StockCostLayer(models.Model):
    """طبقة تكلفة (دفعة استلام) — أساس طريقة FIFO.

    كل استلام ينشئ طبقة بكمية وسعر تكلفة؛ والصرف يستهلك الأقدم أولًا.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="cost_layers",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="cost_layers",
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="المخزن",
        related_name="cost_layers",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        verbose_name="المنتج",
        related_name="cost_layers",
    )
    # التشغيلة التي جاءت منها الطبقة (للمنتجات المتتبعة بالتشغيلة).
    # تُوسم طبقات الاستلام برقم التشغيلة فيصرف الجرد/التحويل من تكلفة
    # التشغيلة نفسها لا من أقدم طبقة في المخزن. NULL = طبقة غير موسومة
    # (منتج غير متتبع بالتشغيلة، أو حركة سبقت ربط الطبقة بالتشغيلة).
    batch = models.ForeignKey(
        "retail.ProductBatch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="cost_layers",
    )
    # السيريال الذي جاءت منه الطبقة (للمنتجات المتتبعة بالسيريال).
    # الوحدة المتتبعة بالسيريال تُكلَّف بتكلفتها هي (تحديد بعينه) لا
    # بأقدم طبقة في المخزن: سيارة مستلمة بـ٧٠٠ ألف تُباع بسيارة أخرى
    # مستلمة بـ٥٠٠ ألف لو صُرفت الطبقات بترتيب FIFO على مستوى الصنف
    # (الموديل) — فيقلّ 5000 ويعلو 1200 بالفارق. تُوسم طبقة الاستلام
    # بسيريالها فتُصرف وحدها عند بيع ذلك السيريال. NULL = طبقة غير
    # موسومة (صنف غير متتبع بالسيريال، أو حركة سبقت ربط الطبقة).
    serial = models.ForeignKey(
        "retail.ProductSerial",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="السيريال",
        related_name="cost_layers",
    )
    quantity = models.DecimalField("الكمية المتبقية", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=14, decimal_places=4)
    # تاريخ استلام الطبقة (تاريخ المستند) — ترتيب FIFO يمشي عليه:
    # استلام مؤرخ في الماضي رُحّل متأخرًا يُصرف قبل استلام أقدم منه
    # ترحيلًا وأحدث تاريخًا. NULL = بلا تاريخ مستند (تاريخ الإنشاء).
    received_date = models.DateField("تاريخ الاستلام", null=True, blank=True, db_index=True)
    source_type = models.CharField("نوع المصدر", max_length=64, blank=True)
    source_id = models.CharField("رقم المصدر", max_length=64, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "طبقة تكلفة"
        verbose_name_plural = "طبقات التكلفة"
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["serial"], name="stock_layer_serial_idx")]

    def __str__(self):
        return f"{self.product.name} @ {self.branch.name}: {self.quantity} × {self.unit_cost}"


class StockLayerConsumption(models.Model):
    """سطر صرف من طبقة تكلفة: أنهي طبقة استُهلكت، وبكام، وبأي تكلفة.

    تفصيل الطبقات موجود أصلًا كنص JSON على بند المستند، لكن السؤال الذي
    يفرّق الربح الحقيقي عن التقدير — «مين صرف من طبقات الشحنة دي وبكام» —
    لا يُسأل SQL على JSON في كل فاتورة. السطر هنا يُكتب في نقطة واحدة
    (``retail.costing._log_movement``) وقت أي حركة صرف، فيبقى السجل
    مفهرسًا وقابلًا للجمع بالقرش.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="layer_consumptions",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="layer_consumptions",
    )
    # الحركة التي نتجت عن الصرف. SET_NULL لا CASCADE: سطر الصرف شاهد على
    # تكلفة خرجت فعلًا، وحذف حركة (تصحيح إداري) لا يجوز أن يمحو الأثر.
    movement = models.ForeignKey(
        "StockMovement",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حركة المخزون",
        related_name="layer_consumptions",
    )
    layer = models.ForeignKey(
        StockCostLayer,
        on_delete=models.CASCADE,
        verbose_name="طبقة التكلفة",
        related_name="consumptions",
    )
    quantity = models.DecimalField("الكمية المصروفة", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=14, decimal_places=4)
    # المستند الذي سبّب الصرف (فاتورة بيع، إذن تسليم، تحويل، صرف مشروع…)
    # بنفس نوعه ورقمه كما في سجل الحركة — منه يُقرأ إيراد السطر.
    source_type = models.CharField("نوع المصدر", max_length=64, blank=True)
    source_id = models.CharField("رقم المصدر", max_length=64, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "صرف من طبقة تكلفة"
        verbose_name_plural = "صرف من طبقات التكلفة"
        ordering = ["id"]
        indexes = [
            models.Index(fields=["layer"], name="layer_consumption_layer_idx"),
            models.Index(fields=["source_type", "source_id"], name="layer_consumption_source_idx"),
        ]

    def __str__(self):
        return f"{self.layer_id}: {self.quantity} × {self.unit_cost}"


class StockMovement(models.Model):
    """سجل حركة مخزون — كل تغيير في الكمية والتكلفة يُسجَّل هنا (جرد مستمر)."""

    class Kind(models.TextChoices):
        PURCHASE_RECEIPT = "PURCHASE_RECEIPT", "استلام مشتريات"
        SALE = "SALE", "بيع"
        SALES_RETURN = "SALES_RETURN", "مرتجع مبيعات"
        PURCHASE_RETURN = "PURCHASE_RETURN", "مرتجع مشتريات"
        TRANSFER_IN = "TRANSFER_IN", "تحويل وارد"
        TRANSFER_OUT = "TRANSFER_OUT", "تحويل صادر"
        DELIVERY = "DELIVERY", "إذن تسليم"
        ADJUSTMENT_GAIN = "ADJUSTMENT_GAIN", "تسوية (زيادة)"
        ADJUSTMENT_LOSS = "ADJUSTMENT_LOSS", "تسوية (عجز)"
        # تلف بضاعة مصنّف: عجز سببه التلف لا فرق جرد ولا تسوية يدوية.
        # التصنيف في نوع الحركة نفسه هو ما يجعل تقرير التلف منفصلًا عن
        # فروقات الجرد، والقيد يبقى على 5200 (لا حساب جديد في الدليل).
        DAMAGE = "DAMAGE", "تلف"
        PROJECT_ISSUE = "PROJECT_ISSUE", "صرف لمشروع مقاولات"
        OPENING = "OPENING", "رصيد افتتاحي"
        OPENING_REVERSAL = "OPENING_REVERSAL", "عكس رصيد افتتاحي"
        # تخفيض قيمة مخزون لصافي القيمة البيعية (NRV) — حركة بكمية صفر
        # توثّق إعادة التقييم؛ الكمية لا تتغير، التكلفة فقط.
        NRV_WRITE_DOWN = "NRV_WRITE_DOWN", "تخفيض قيمة مخزون (NRV)"
        # عكس التخفيض: حركة بكمية صفر تعيد القيمة المخفَّضة — بدونها لا
        # يظهر ردّ التقييم في دفتر الحركة ولا يُطابق رصيد الفترة.
        NRV_REVERSAL = "NRV_REVERSAL", "عكس تخفيض قيمة مخزون (NRV)"
        SERVICE_ISSUE = "SERVICE_ISSUE", "صرف خامة لأمر شغل خدمة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="stock_movements",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="stock_movements",
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المخزن",
        related_name="stock_movements",
    )
    location = models.ForeignKey(
        "warehouses.StorageLocation",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="موقع التخزين",
        related_name="stock_movements",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        verbose_name="المنتج",
        related_name="stock_movements",
    )
    kind = models.CharField("نوع الحركة", max_length=24, choices=Kind.choices)
    quantity = models.DecimalField("الكمية (موجبة=دخول، سالبة=خروج)", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=14, decimal_places=4, default=Decimal("0"))
    # تاريخ الحركة الفعلي: تاريخ المستند الذي أنشأ الحركة، مستقل عن
    # تاريخ إنشائها. مستند مؤرخ في الماضي رُحّل متأخرًا يبقى في الدفتر
    # وترتيب FIFO بتاريخه هو، لا بتاريخ الترحيل. NULL = مستند بلا
    # تاريخ — تُقرأ الحركة بتاريخ إنشائها (السلوك القديم نفسه).
    movement_date = models.DateField("تاريخ الحركة", null=True, blank=True, db_index=True)
    source_type = models.CharField("نوع المصدر", max_length=64, blank=True)
    source_id = models.CharField("رقم المصدر", max_length=64, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "حركة مخزون"
        verbose_name_plural = "حركات المخزون"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["company", "branch", "created_at"]),
            # دفتر حركة المخزون: تصفية (شركة، مخزن، صنف) وترتيب/تجميع بالتاريخ.
            models.Index(fields=["company", "warehouse", "product", "created_at"]),
            # مطابقة الطبقات ودفتر صنف واحد عبر الفروع.
            models.Index(fields=["company", "product", "created_at"]),
        ]

    @property
    def total_cost(self) -> Decimal:
        return (self.quantity * self.unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def __str__(self):
        return f"{self.get_kind_display()} {self.product.name} {self.quantity}"


class OpeningStock(models.Model):
    """رصيد مخزون افتتاحي موثق — يُنشأ ويُعكس بالخدمة فقط."""

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="opening_stock"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع", related_name="opening_stock"
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المخزن",
        related_name="opening_stock",
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, verbose_name="المنتج", related_name="opening_stock")
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=14, decimal_places=4)
    value = models.DecimalField("القيمة", max_digits=14, decimal_places=2, default=Decimal("0"))
    opening_date = models.DateField("تاريخ الافتتاح")
    # أثر التتبع للرصيد الافتتاحي: منتج متتبع بالتشغيلة يُفتتح برقم تشغيلة
    # (وتاريخ صلاحية اختياري)، والمتتبع بالسيريال بأرقام سيريالاته. بلا
    # هذه الحقول كان الرصيد الافتتاحي يدخل Stock وحده، فتبقى تشغيلات/سيريالات
    # المنتج صفرًا ولا يقدر البيع يخرج منه.
    batch_number = models.CharField("رقم التشغيلة الافتتاحية", max_length=64, blank=True)
    expiry_date = models.DateField("تاريخ صلاحية التشغيلة", null=True, blank=True)
    serial_numbers = models.JSONField("أرقام سيريال الافتتاح", default=list, blank=True)
    status = models.CharField("الحالة", max_length=10, choices=Status.choices, default=Status.POSTED)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="opening_stock",
    )
    reversal_journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد العكس",
        related_name="opening_stock_reversal",
    )
    notes = models.TextField("ملاحظات", blank=True)
    reversal_reason = models.TextField("سبب العكس", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="opening_stock_created",
    )
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عكسها",
        related_name="opening_stock_reversed",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    reversed_at = models.DateTimeField("تاريخ العكس", null=True, blank=True)

    class Meta:
        verbose_name = "رصيد مخزون افتتاحي"
        verbose_name_plural = "أرصدة المخزون الافتتاحية"
        ordering = ["-opening_date", "-id"]


class SalesInvoice(NumberedDocumentMixin, models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "CASH", "نقدي"
        BANK = "BANK", "بنك"
        CREDIT = "CREDIT", "آجل"
        MIXED = "MIXED", "مختلط (نقدي + بنك)"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        PENDING_APPROVAL = "PENDING_APPROVAL", "بانتظار الاعتماد"
        APPROVED = "APPROVED", "معتمدة"
        REJECTED = "REJECTED", "مرفوضة"
        POSTED = "POSTED", "مرحّلة"
        REVERSED = "REVERSED", "معكوسة"
        # ملغاة قبل الترحيل: فاتورة معتمدة تعذّر ترحيلها (بضاعة غير
        # متوفرة مثلًا) ولم تُرحَّل ولا تحمل قيدًا — تُخرج من موانع
        # إقفال السنة بدل أن تبقى عالقة بلا مخرج.
        CANCELLED = "CANCELLED", "ملغاة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="sales_invoices",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="sales_invoices",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="sales_invoices",
    )
    # مخزن الصرف (اختياري): بلا تحديد يُصرف من المخزن الافتراضي للفرع
    # (السلوك القائم). بتحديده يخرج الصنف وتكلفته من هذا المخزن وحده،
    # ويُرفض الترحيل إن لم يكفِ رصيده — بلا سحب صامت من مخزن آخر.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مخزن الصرف",
        related_name="sales_invoices",
    )
    sales_order = models.ForeignKey(
        "SalesOrder",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أمر البيع",
        related_name="invoices",
    )
    number = models.CharField("رقم الفاتورة", max_length=32, blank=True, default="")
    invoice_date = models.DateField("التاريخ")
    # تاريخ الاستحقاق — من شرط سداد العميل عند الإنشاء (قابل للتجاوز).
    due_date = models.DateField("تاريخ الاستحقاق", null=True, blank=True)
    # الافتراضي آجل لا نقدي: فاتورة تُنشأ بلا اختيار صريح ليست تحصيلًا.
    # كانت «نقدي» افتراضًا، فترحيل مسودة بلا اختيار ينشئ دفعة كاملة على
    # الفاتورة ويقلب حالتها «مسدد» والمستحق صفرًا بلا أي نقد دخل الخزينة.
    payment_method = models.CharField(
        "طريقة الدفع",
        max_length=8,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CREDIT,
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة/البنك",
        related_name="sales_invoices",
    )
    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    # اعتماد المدير: سبب الرفض يظهر للموظف، والمعتمِد ووقته للسجل.
    rejection_reason = models.TextField("سبب الرفض", blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="اعتمدها",
        related_name="approved_sales_invoices",
    )
    approved_at = models.DateTimeField("وقت الاعتماد", null=True, blank=True)
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    discount_total = models.DecimalField("خصم الفاتورة", **MONEY, default=Decimal("0"))
    # خصم تعديل السعر اليدوي (نقطة البيع): الفرق بين سعر الكتالوج وسعر
    # البيع المخفَّض، بعملة الفاتورة. لا يدخل discount_total (السعر نفسه
    # هو المخفَّض، فطرحه ثانيةً يخصم مرتين)، لكنه خصم فعلي: سياسة الخصم
    # وتقاريرها تقرأه، وإلا رأت خصمًا أقل من الحقيقة (LM-001).
    manual_price_discount = models.DecimalField("خصم تعديل السعر اليدوي", **MONEY, default=Decimal("0"))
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
        related_name="sales_invoices",
    )
    exchange_rate = models.DecimalField("سعر الصرف", max_digits=14, decimal_places=6, default=Decimal("1"))
    subtotal_fc = models.DecimalField("الإجمالي قبل الضريبة (عملة أجنبية)", **MONEY, default=Decimal("0"))
    discount_total_fc = models.DecimalField("خصم الفاتورة (عملة أجنبية)", **MONEY, default=Decimal("0"))
    # الجزء من الخصم الذي جاء من قائمة الأسعار (خصم القائمة + خصم البند +
    # شريحة الكمية) — لقطة وقت الحفظ بعملة الفاتورة. خصم سياسة معتمدة
    # على القائمة لا يحتاج اعتماد خصم يدوي، فيُطرح من فحص سياسة الخصم
    # عند الحفظ والترحيل بدل أن يعطّل كل فاتورة بخصم قائمة فوق الحد.
    price_list_discount_fc = models.DecimalField("خصم قائمة الأسعار (عملة الفاتورة)", **MONEY, default=Decimal("0"))
    price_list_discount = models.DecimalField("خصم قائمة الأسعار", **MONEY, default=Decimal("0"))
    tax_total_fc = models.DecimalField("الضريبة (عملة أجنبية)", **MONEY, default=Decimal("0"))
    total_fc = models.DecimalField("الإجمالي (عملة أجنبية)", **MONEY, default=Decimal("0"))
    # خصم المنبع الذي يخصمه العميل منا (فاتورة آجلة فقط): نسبة على
    # الصافي قبل الضريبة؛ يخفّض المستحق على العميل (1100) ويُثبت
    # مدينة على 1140 «ضريبة خصم منبع مدينة».
    # مركز التكلفة (بند ٨٧): يُسند على سطري الإيراد (4xxx) وتكلفة
    # المبيعات (5xxx) في قيد الفاتورة، فيُقاس الهامش لكل مركز.
    cost_center = models.ForeignKey(
        "cost_centers.CostCenter",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مركز التكلفة",
        related_name="sales_invoices",
    )
    wht_rate = models.DecimalField(
        "نسبة خصم المنبع %",
        max_digits=5,
        decimal_places=2,
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )
    wht_amount = models.DecimalField("خصم المنبع", **MONEY, default=Decimal("0"))
    wht_amount_fc = models.DecimalField("خصم المنبع (عملة أجنبية)", **MONEY, default=Decimal("0"))
    # قائمة الأسعار المطبقة على الفاتورة (اختياري — تُورَّث من العميل أو
    # الافتراضية عند الإنشاء؛ السعر الصريح في البند يلغيها دائمًا).
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة الأسعار",
        related_name="sales_invoices",
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="sales_invoice",
    )
    reversal_of = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عكس فاتورة",
        related_name="reversals",
    )
    notes = models.TextField("ملاحظات", blank=True)
    # شروط الفاتورة المكتوبة للعميل (سداد/تسليم) — منفصلة عن الملاحظات
    # الداخلية: تظهر في شاشة المستند وتُطبع معه.
    terms = models.TextField("الشروط", blank=True)
    # مرجع أمر شراء العميل (PO) كما كتبه العميل — نص حر للبحث والمطابقة.
    po_reference = models.CharField("مرجع أمر شراء العميل", max_length=64, blank=True)
    # البائع المسؤول عن الفاتورة (مستخدم من نفس الشركة) — للمتابعة
    # وتقارير البائعين، لا أثر محاسبيًا له.
    salesman = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="البائع",
        related_name="sales_invoices_as_salesman",
    )
    # عمولة المندوب: نسبة على صافي إيراد الفاتورة (بعد الخصم والإضافات)
    # تُستحق عند الترحيل بقيد مستقل الطرفين — مدين مصروف العمولة / دائن
    # عمولة مستحقة للمندوب — فلا تمسّ قيد الإيراد ولا ذمة العميل.
    # صفر = بلا عمولة فلا يُرحّل أي سطر. الحسابان من ربط إعدادات الشركة
    # (SalesmanCommissionSettings) لا من إنشاء صامت في الشجرة.
    commission_rate = models.DecimalField("نسبة عمولة المندوب %", max_digits=5, decimal_places=2, default=Decimal("0"))
    commission_amount = models.DecimalField("عمولة المندوب", **MONEY, default=Decimal("0"))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "فاتورة مبيعات"
        verbose_name_plural = "فواتير المبيعات"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_salesinvoice_company_number",
            ),
            # نسبة خصم المنبع 0–100: كانت بلا سقف، فنسبة 250% على فاتورة
            # بوليصة (خصم منبع قابل للضبط قبل الترحيل) تقلب الصافي سالبًا
            # وتُرحّل قيدًا بمبلغ غير معنى (بند ٣٦).
            models.CheckConstraint(
                condition=models.Q(wht_rate__gte=0) & models.Q(wht_rate__lte=100),
                name="ck_salesinvoice_wht_rate_range",
            ),
        ]
        ordering = ["-invoice_date", "-id"]
        indexes = [models.Index(fields=["company", "branch", "invoice_date"])]

    def __str__(self):
        return f"{self.number} — {self.total}"

    def clean(self):
        super().clean()
        # رقم مكتوب بيد المستخدم بصيغة غير صيغة الترقيم (INV-أرقام بالأصفار)
        # يُرفض هنا لأي كاتب يتجاوز المسلسل: لوحة الإدارة، الاستيراد، أي
        # سكربت. المسلسل يفحصه عند الحفظ، وهذا يغطي بقية المسارات — وإلا دخل
        # رقم بصيغة أخرى فصار «INV-500» و«INV-00500» رقمين مختلفين لقارئ واحد.
        # المسودة وحدها: المستند المرحّل لا يُعدَّل رقمه أصلًا، ومستند قديم أو
        # مستورد برقم بصيغة أخرى يظل قابلًا للترحيل كما هو.
        # طريقة الدفع تتبع نوع حساب الخزينة: فاتورة BANK على درج نقدي تُقيَّد
        # الدفعة بنكًا بينما النقد يدخل الدرج فعلًا، وإغلاق الوردية يحسب
        # النقد وحده فيظهر عجز وهمي — والعكس في النقدي على حساب بنكي.
        # الحارس هنا لا في المسلسل وحده: الاستيراد وأي كتابة خدمية تتجاوز
        # المسلسل، والفرق يظهر في التسوية بعد شهور.
        if self.treasury_account_id and self.payment_method in (
            self.PaymentMethod.CASH,
            self.PaymentMethod.BANK,
        ):
            from treasury.models import TreasuryAccount

            kind = self.treasury_account.kind
            if self.payment_method == self.PaymentMethod.CASH and kind != TreasuryAccount.Kind.CASH:
                raise ValidationError(
                    {"treasury_account": "الفاتورة النقدية تحتاج حساب خزينة نقديًا (صندوق)، لا حسابًا بنكيًا."}
                )
            if self.payment_method == self.PaymentMethod.BANK and kind == TreasuryAccount.Kind.CASH:
                raise ValidationError({"treasury_account": "الفاتورة البنكية تحتاج حساب خزينة بنكيًا، لا صندوقًا نقديًا."})
        if self.status == self.Status.DRAFT and (self.number or "").strip():
            from core.numbering import manual_number_problem

            problem = manual_number_problem("INV", self.number, "فاتورة البيع")
            if problem is not None:
                raise ValidationError({"number": problem})


class SalesInvoiceLine(UnitFactorMixin, models.Model):
    invoice = models.ForeignKey(
        SalesInvoice,
        on_delete=models.CASCADE,
        verbose_name="الفاتورة",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="invoice_lines",
    )
    sales_order_line = models.ForeignKey(
        "SalesOrderLine",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند أمر البيع الأصلي",
        related_name="converted_invoice_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    # الوحدة التي أُدخل بها البند ومعاملها وقت الإدخال (لقطة محفوظة):
    # تغيير معامل الصنف لاحقًا لا يغيّر مستندًا قديمًا أبدًا — نفس مبدأ
    # سعر الصرف المحفوظ على الفاتورة. الكمية أعلاه بوحدة الإدخال،
    # و`base_quantity` هي كمية المخزون بالوحدة الأساسية.
    unit = models.ForeignKey(
        "UnitOfMeasure",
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
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)
    description = models.CharField("وصف البند", max_length=255, blank=True)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    # الكود الضريبي المرجعي للبند — يملأ النسبة المخزنة عند الإدخال،
    # لكن النسبة المخزنة تظل مصدر الحقيقة للتقارير والإقرار.
    tax_code = models.ForeignKey(
        "tax.TaxCode",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الكود الضريبي",
        related_name="sales_invoice_lines",
    )
    discount_amount = models.DecimalField("خصم البند", **MONEY, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))
    # تكلفة البضاعة المباعة الفعلية لهذا البند (من محرك التكلفة عند الترحيل).
    unit_cost = models.DecimalField("تكلفة الوحدة الفعلية", max_digits=14, decimal_places=4, default=Decimal("0"))
    cogs_amount = models.DecimalField("تكلفة البند", **MONEY, default=Decimal("0"))
    # الجزء من البند الذي كان مسلَّمًا مسبقًا بإذن تسليم + تكلفته
    # (من 1210 لا من 1200) — حتى يعكس العكس الجزء الصحيح فقط.
    delivered_quantity = models.DecimalField(
        "الكمية المُسلَّمة من البند", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    delivered_cogs = models.DecimalField("تكلفة الجزء المُسلَّم", **MONEY, default=Decimal("0"))
    layer_breakdown = models.JSONField("تفصيل طبقات التكلفة المستهلَكة", default=list, blank=True)
    # التشغيلة التي صُرف منها هذا البند (لمنتج متتبع بالتشغيلة) — يُحدَّد
    # عند إنشاء الفاتورة، ويُتحقق منه عند الترحيل (كمية كافية + غير منتهٍ).
    batch = models.ForeignKey(
        "ProductBatch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="sales_invoice_lines",
    )

    class Meta:
        verbose_name = "بند فاتورة"
        verbose_name_plural = "بنود الفواتير"
        constraints = [
            # نفس المنتج بتشغيلات مختلفة بنود مشروعة، فالفريد
            # على (فاتورة، منتج) لغير المتتبع، وعلى الثلاثي للمتتبع.
            models.UniqueConstraint(
                fields=["invoice", "product"],
                condition=models.Q(batch__isnull=True),
                name="uniq_invoice_product",
            ),
            models.UniqueConstraint(
                fields=["invoice", "product", "batch"],
                condition=models.Q(batch__isnull=False),
                name="uniq_invoice_product_batch",
            ),
        ]

    def save(self, *args, **kwargs):
        gross = self.quantity * self.unit_price
        self.line_total = (gross - (self.discount_amount or Decimal("0"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.product.name} × {self.quantity}"


class SalesPayment(models.Model):
    """دفعة على فاتورة مبيعات — تدعم الدفع المختلط (نقدي + بنك)."""

    class Method(models.TextChoices):
        CASH = "CASH", "نقدي"
        BANK = "BANK", "تحويل بنكي"

    invoice = models.ForeignKey(
        SalesInvoice,
        on_delete=models.CASCADE,
        verbose_name="الفاتورة",
        related_name="payments",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="sales_payments",
    )
    method = models.CharField("الطريقة", max_length=8, choices=Method.choices, default=Method.CASH)
    amount = models.DecimalField("المبلغ", **MONEY)
    payment_date = models.DateField("تاريخ الدفع", default=timezone.localdate)
    # وقت تسجيل القبض: `payment_date` تاريخ يوم فقط، ومطابقة وردية
    # نقطة البيع تحتاج وقت الحركة داخل الوردية (فاتورة أُنشئت قبل الوردية
    # ورقمت وقُبضت داخلها، وورديتان في يوم واحد) — بند ٢/٩.
    created_at = models.DateTimeField("وقت القبض", auto_now_add=True, null=True)

    class Meta:
        verbose_name = "دفعة فاتورة"
        verbose_name_plural = "دفعات الفواتير"
        # مطابقة وردية نقطة البيع: دفعات درج واحد في نافذة زمنية (M-039).
        # بلا فهرس مركب كان الإغلاق يمسح كل دفعات الخزينة عبر التاريخ.
        indexes = [models.Index(fields=["treasury_account", "method", "created_at"])]

    def __str__(self):
        return f"{self.invoice.number} — {self.amount} ({self.get_method_display()})"


# ---------------------------------------------------------------------------
# مستندات المرحلة التجارية الثانية: عروض أسعار، أوامر بيع، مرتجعات،
# تحويلات وتسويات مخزون، إيصالات عملاء، وجلسات نقاط البيع.
# ---------------------------------------------------------------------------


class SalesQuotation(NumberedDocumentMixin, models.Model):
    """عرض سعر — لا يؤثر على المخزون أو الحسابات حتى يُقبل ويتحول لأمر."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        SENT = "SENT", "مُرسل"
        ACCEPTED = "ACCEPTED", "مقبول"
        REJECTED = "REJECTED", "مرفوض"
        EXPIRED = "EXPIRED", "منتهي"
        CONVERTED = "CONVERTED", "تحوّل لأمر بيع"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="sales_quotations",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="sales_quotations",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="sales_quotations",
    )
    number = models.CharField("رقم العرض", max_length=32, blank=True, default="")
    quotation_date = models.DateField("التاريخ")
    valid_until = models.DateField("صالح حتى", null=True, blank=True)
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة الأسعار",
        related_name="sales_quotations",
    )
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    discount_total = models.DecimalField("الخصم", **MONEY, default=Decimal("0"))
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
        verbose_name = "عرض سعر"
        verbose_name_plural = "عروض الأسعار"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_salesquotation_company_number",
            ),
        ]
        ordering = ["-quotation_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.total}"


class SalesQuotationLine(models.Model):
    quotation = models.ForeignKey(
        SalesQuotation,
        on_delete=models.CASCADE,
        verbose_name="العرض",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="quotation_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    discount_amount = models.DecimalField("خصم البند", **MONEY, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند عرض سعر"
        verbose_name_plural = "بنود عروض الأسعار"

    def save(self, *args, **kwargs):
        gross = self.quantity * self.unit_price
        self.line_total = (gross - (self.discount_amount or Decimal("0"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        super().save(*args, **kwargs)


class SalesOrder(NumberedDocumentMixin, models.Model):
    """أمر بيع — من عرض سعر مقبول أو مباشر. لا يرحّل قيدًا ولا يخصم مخزونًا."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        CONFIRMED = "CONFIRMED", "مؤكد"
        INVOICED = "INVOICED", "تم فوترته"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="sales_orders",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="sales_orders",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="sales_orders",
    )
    quotation = models.ForeignKey(
        SalesQuotation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عرض السعر",
        related_name="orders",
    )
    number = models.CharField("رقم الأمر", max_length=32, blank=True, default="")
    order_date = models.DateField("التاريخ")
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة الأسعار",
        related_name="sales_orders",
    )
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", **MONEY, default=Decimal("0"))
    discount_total = models.DecimalField("الخصم", **MONEY, default=Decimal("0"))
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
        verbose_name = "أمر بيع"
        verbose_name_plural = "أوامر البيع"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_salesorder_company_number",
            ),
        ]
        ordering = ["-order_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.total}"


class SalesOrderLine(models.Model):
    order = models.ForeignKey(
        SalesOrder,
        on_delete=models.CASCADE,
        verbose_name="الأمر",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="order_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    invoiced_quantity = models.DecimalField("الكمية المُفوترة", max_digits=14, decimal_places=3, default=Decimal("0"))
    # الكمية المُسلَّمة بأذونات تسليم + تكلفتها + ما فُوتر منها مسلَّمًا.
    # تُستخدم عند ترحيل فاتورة من أمر: الجزء المسلَّم تُؤخذ تكلفته من
    # حساب 1210 «بضاعة مسلّمة لم تُفوتر» بدل 1200، فلا يُخصم المخزون مرتين.
    delivered_quantity = models.DecimalField("الكمية المُسلَّمة", max_digits=14, decimal_places=3, default=Decimal("0"))
    delivered_cost = models.DecimalField("تكلفة الكمية المُسلَّمة", **MONEY, default=Decimal("0"))
    delivered_invoiced_quantity = models.DecimalField(
        "الكمية المُسلَّمة المُفوترة", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    discount_amount = models.DecimalField("خصم البند", **MONEY, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))

    class Meta:
        verbose_name = "بند أمر بيع"
        verbose_name_plural = "بنود أوامر البيع"

    def save(self, *args, **kwargs):
        gross = self.quantity * self.unit_price
        self.line_total = (gross - (self.discount_amount or Decimal("0"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        super().save(*args, **kwargs)


class SalesOrderReservation(models.Model):
    """حجز مخزون لأمر بيع مؤكد — كمية محجوزة تُخصم من المتاح لا من الرصيد.

    بلا الحجز كان أمر مؤكد 40 لا يمنع بيع نفس الكمية لعميل آخر (البيع
    يقرأ الرصيد الفعلي وحده). الحجز سطر لكل بند أمر، يُحرَّر عند الإلغاء
    أو عند فوترة الكمية، فلا يبقى حجز معلّق على أمر انتهى.
    """

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, verbose_name="الشركة")
    branch = models.ForeignKey("core.Branch", on_delete=models.CASCADE, verbose_name="الفرع")
    order = models.ForeignKey(
        SalesOrder, on_delete=models.CASCADE, verbose_name="أمر البيع", related_name="reservations"
    )
    order_line = models.ForeignKey(
        SalesOrderLine, on_delete=models.CASCADE, verbose_name="بند الأمر", related_name="reservations"
    )
    product = models.ForeignKey(Product, on_delete=models.CASCADE, verbose_name="الصنف", related_name="reservations")
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="المخزن",
        related_name="reservations",
    )
    quantity = models.DecimalField("الكمية المحجوزة", max_digits=14, decimal_places=3, default=Decimal("0"))
    released = models.BooleanField("محرَّر", default=False)
    released_at = models.DateTimeField("تاريخ التحرير", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "حجز مخزون لأمر بيع"
        verbose_name_plural = "حجوزات مخزون أوامر البيع"
        ordering = ["-id"]

    def __str__(self):
        return f"{self.order_id}/{self.product_id} — {self.quantity}"


class SalesReturn(NumberedDocumentMixin, models.Model):
    """مرتجع مبيعات — يعيد المخزون بتكلفة البيع الأصلية ويعكس قيد البيع."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="sales_returns",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="sales_returns",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="العميل",
        related_name="sales_returns",
    )
    sales_invoice = models.ForeignKey(
        SalesInvoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فاتورة البيع",
        related_name="returns",
    )
    # قائمة الأسعار التي سعّرت المرتجع — تُورّث من فاتورة البيع التي بُني
    # عليها (أسعار بنودها حلّت من قائمتها)، وتبقى فارغة للمرتجع المستقل
    # بأسعار مُدخلة يدويًا. الحفظ أثر فقط: لا يغيّر حلّ السعر.
    price_list = models.ForeignKey(
        "price_lists.PriceList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قائمة الأسعار",
        related_name="sales_returns",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="حساب رد المبلغ",
        related_name="sales_returns",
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
    discount_total = models.DecimalField("الخصم", **MONEY, default=Decimal("0"))
    # صافي بنود الإضافة/الخصم المرنة المعكوسة مع هذا المرتجع
    # (إضافة موجبة وخصم سالب) وضريبتها وتفصيلها — داخل subtotal/tax_total.
    adjustments_total = models.DecimalField("صافي البنود المرنة المعكوسة", **MONEY, default=Decimal("0"))
    adjustments_tax_total = models.DecimalField("ضريبة البنود المرنة المعكوسة", **MONEY, default=Decimal("0"))
    adjustments_detail = models.JSONField("تفصيل البنود المرنة المعكوسة", default=list, blank=True)
    tax_total = models.DecimalField("الضريبة", **MONEY, default=Decimal("0"))
    total = models.DecimalField("الإجمالي", **MONEY, default=Decimal("0"))
    # الجزء المردود نقدًا من الخزينة عند الترحيل (NULL للمرتجعات القديمة).
    # سقفه ما حُصّل فعلًا على الفاتورة الأصلية، والباقي يخفّض 1100: رد نقد
    # لفاتورة لم تُحصّل كان يخرج نقدًا ويترك الذمة كما هي — العميل مطالب
    # بالثمن والشركة ردّت ثمن بضاعة ما قبضتش تمنها.
    refund_cash_amount = models.DecimalField("المردود نقدًا عند الترحيل", **MONEY, null=True, blank=True)
    # نصيب المرتجع من الذمة المدينة (1100) عند الترحيل: صافي المرتجع ناقص
    # النقد الذي قفل الذمة فعلًا. يُخزَّن على المستند لأن الكشوف التاريخية
    # لا يجوز أن تتغيّر بتحصيل لاحق — الرقم المحسوب وقت القراءة يتغيّر
    # بأثر رجعي فيُعيد كتابة كشف شهر مقفول.
    refund_ar_amount = models.DecimalField("المخصوم من الذمة عند الترحيل", **MONEY, null=True, blank=True)
    # مرتجع فاتورة بعملة أجنبية: لقطة سعر صرف الفاتورة وإجماليات المرتجع
    # بعملة الفاتورة. تُملأ لمرتجعات الفواتير الأجنبية فقط، وتبقى NULL
    # للمرتجعات القديمة ومرتجعات العملة الأساسية (منطقها كما هو: كل
    # المبالغ بالأساسي). الإجماليات الأساسية أعلاه تُحسب بتحويل هذه
    # بسعر الفاتورة نفسه، لا بسعر يوم المرتجع.
    exchange_rate = models.DecimalField("سعر صرف الفاتورة", max_digits=14, decimal_places=6, null=True, blank=True)
    subtotal_fc = models.DecimalField("الإجمالي قبل الضريبة بعملة الفاتورة", **MONEY, null=True, blank=True)
    discount_total_fc = models.DecimalField("الخصم بعملة الفاتورة", **MONEY, null=True, blank=True)
    tax_total_fc = models.DecimalField("الضريبة بعملة الفاتورة", **MONEY, null=True, blank=True)
    adjustments_tax_total_fc = models.DecimalField("ضريبة البنود المرنة بعملة الفاتورة", **MONEY, null=True, blank=True)
    total_fc = models.DecimalField("الإجمالي بعملة الفاتورة", **MONEY, null=True, blank=True)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="sales_return",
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
        verbose_name = "مرتجع مبيعات"
        verbose_name_plural = "مرتجعات المبيعات"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_salesreturn_company_number",
            ),
        ]
        ordering = ["-return_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.total}"


class SalesReturnLine(UnitFactorMixin, models.Model):
    sales_return = models.ForeignKey(
        SalesReturn,
        on_delete=models.CASCADE,
        verbose_name="المرتجع",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="return_lines",
    )
    invoice_line = models.ForeignKey(
        SalesInvoiceLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند الفاتورة الأصلي",
        related_name="return_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    # الوحدة ومعاملها وقت الإدخال (لقطة محفوظة) — نفس منطق بند الفاتورة.
    unit = models.ForeignKey(
        "UnitOfMeasure",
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
    unit_price = models.DecimalField("سعر الوحدة", **MONEY)
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    discount_amount = models.DecimalField("خصم البند", **MONEY, default=Decimal("0"))
    line_total = models.DecimalField("إجمالي البند", **MONEY, default=Decimal("0"))
    # تكلفة الوحدة التي عاد بها المخزون (من بند الفاتورة الأصلي).
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=14, decimal_places=4, default=Decimal("0"))
    cogs_amount = models.DecimalField("التكلفة المستردة", **MONEY, default=Decimal("0"))
    layer_breakdown = models.JSONField("تفصيل طبقات التكلفة المستردة", default=list, blank=True)
    # التشغيلة التي يُعاد إليها هذا البند (افتراضيًا تشغيلة بند الفاتورة
    # الأصلي)؛ والسيريالات المُعادة (إلزامية لمنتج متتبع بالسيريال).
    batch = models.ForeignKey(
        "ProductBatch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="sales_return_lines",
    )
    serial_numbers = models.JSONField(
        "أرقام السيريال المُعادة",
        default=list,
        blank=True,
    )

    class Meta:
        verbose_name = "بند مرتجع مبيعات"
        verbose_name_plural = "بنود مرتجعات المبيعات"

    def save(self, *args, **kwargs):
        # بند بلا سعر: يرث سعر بند الفاتورة الأصلية (المرتجع يعكس البيع
        # بالسعر نفسه)، وبلا بند أصلي يُرفض برسالة صريحة. الضرب في None
        # كان يُسقط الحفظ بـTypeError بدل رفض مفهوم.
        if self.unit_price is None:
            invoice_line = self.invoice_line
            if invoice_line is not None and invoice_line.unit_price is not None:
                self.unit_price = invoice_line.unit_price
            else:
                raise ValueError(
                    "بند المرتجع بلا سعر — أدخل سعر الوحدة، أو اربط البند ببند الفاتورة الأصلية "
                    "ليرث سعره؛ لا يُرحَّل مرتجع بسعر مجهول."
                )
        gross = self.quantity * self.unit_price
        self.line_total = (gross - (self.discount_amount or Decimal("0"))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        super().save(*args, **kwargs)


class ProductExchange(NumberedDocumentMixin, models.Model):
    """مستند استبدال منتج — مرتجع بيع + فاتورة بديل، والفرق وحده يُحصَّل أو يُرد.

    المستند لا يكرّر منطق المخزون ولا الذمم: يُرحّل **مرتجع بيع حقيقيًا**
    على الفاتورة الأصلية (فتعود الكمية بطبقة تكلفتها الأصلية ويُعكس
    الإيراد والضريبة)، و**فاتورة بيع حقيقية** للبديل (فتخرج بطبقتها
    وتزيد الإيراد)، ثم يُقيَّد **الفرق وحده** بين إجمالي المستندين.
    لذلك: المرتجع والبديل يظهران في تقاريرهما الطبيعية، والقيدان
    متوازنان كلٌّ في مستنده، ولا يُرحَّل أثر مرتين.

    الفرق بين المستندين يبقى على حساب العميل — وهو وحده ما يُحصَّل منه
    أو يُرد له: ذمته بعد الاستبدال = الفاتورة الأصلية + الفرق. وحين
    يدفع الفرق نقدًا مع المستند يُحدَّد حساب خزينة على المستند فيُنشأ
    سند قبض حقيقي مخصَّص على فاتورة البديل (كشف العميل و1100 يطابقان).
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="product_exchanges",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="product_exchanges",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        verbose_name="العميل",
        related_name="product_exchanges",
    )
    # الفاتورة الأصلية إلزامية: الاستبدال بلا سند بيع يصير باب إخراج مخزون
    # وإدخال إيراد بلا مقابل — نفس قاعدة المرتجع بلا فاتورة.
    sales_invoice = models.ForeignKey(
        SalesInvoice,
        on_delete=models.PROTECT,
        verbose_name="الفاتورة الأصلية",
        related_name="exchanges",
    )
    # خزينة تحصيل الفرق: حين يدفع العميل الفرق نقدًا مع المستند يُنشأ
    # سند قبض حقيقي على هذه الخزينة مخصَّصًا على فاتورة البديل. فارغ =
    # الفرق يبقى على حساب العميل (المبلغ الوحيد الذي يُحصَّل أو يُرد).
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="خزينة تحصيل الفرق",
        related_name="product_exchanges",
    )
    number = models.CharField("رقم الاستبدال", max_length=32, blank=True, default="")
    exchange_date = models.DateField("التاريخ")
    status = models.CharField("الحالة", max_length=10, choices=Status.choices, default=Status.DRAFT)
    # إجماليات الطرفين والفرق — تُحسب عند الحفظ وتُثبَّت عند الترحيل من
    # إجماليات المستندين الفعليين (لا من مدخلات الشاشة)، فالفرق المعروض
    # هو نفسه المرحّل.
    returned_subtotal = models.DecimalField("إجمالي المرتجع قبل الضريبة", **MONEY, default=Decimal("0"))
    returned_tax_total = models.DecimalField("ضريبة المرتجع", **MONEY, default=Decimal("0"))
    returned_total = models.DecimalField("إجمالي المرتجع", **MONEY, default=Decimal("0"))
    replacement_subtotal = models.DecimalField("إجمالي البديل قبل الضريبة", **MONEY, default=Decimal("0"))
    replacement_tax_total = models.DecimalField("ضريبة البديل", **MONEY, default=Decimal("0"))
    replacement_total = models.DecimalField("إجمالي البديل", **MONEY, default=Decimal("0"))
    # الفرق = البديل − المرتجع. موجب: يُحصَّل من العميل. سالب: يُرد له.
    difference = models.DecimalField("فرق السعر", **MONEY, default=Decimal("0"))
    sales_return = models.OneToOneField(
        "retail.SalesReturn",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مرتجع المستند",
        related_name="product_exchange",
    )
    replacement_invoice = models.OneToOneField(
        SalesInvoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فاتورة البديل",
        related_name="source_exchange",
    )
    # سند قبض الفرق (إن حُصّل نقدًا مع المستند) — عكسه جزء من عكس الاستبدال.
    receipt = models.OneToOneField(
        "retail.CustomerReceipt",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="سند تحصيل الفرق",
        related_name="product_exchange",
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
        verbose_name = "استبدال منتج"
        verbose_name_plural = "استبدالات المنتجات"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_productexchange_company_number",
            ),
        ]
        ordering = ["-exchange_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.difference}"


class ProductExchangeLine(UnitFactorMixin, models.Model):
    """بند استبدال: صنف مُرتجع أو صنف بديل بكميته وسعره.

    ``invoice_line`` إلزامي فعليًا في طرف المرتجع (الخدمة تحلّه من
    الفاتورة إن لم يُرسَل) — منه تُقرأ التكلفة الأصلية والضريبة وسقف
    الكمية. طرف البديل بلا ربط: سعره وضريبته من الصنف أو من الشاشة.
    """

    class Side(models.TextChoices):
        RETURNED = "RETURNED", "صنف مُرتجع"
        REPLACEMENT = "REPLACEMENT", "صنف بديل"

    exchange = models.ForeignKey(
        ProductExchange,
        on_delete=models.CASCADE,
        verbose_name="الاستبدال",
        related_name="lines",
    )
    side = models.CharField("الطرف", max_length=12, choices=Side.choices)
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="exchange_lines",
    )
    invoice_line = models.ForeignKey(
        SalesInvoiceLine,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="بند الفاتورة الأصلية",
        related_name="exchange_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit = models.ForeignKey(
        "UnitOfMeasure",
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

    class Meta:
        verbose_name = "بند استبدال"
        verbose_name_plural = "بنود الاستبدال"

    def save(self, *args, **kwargs):
        gross = self.quantity * self.unit_price
        self.line_total = Decimal(gross).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        super().save(*args, **kwargs)


class CustomerReceipt(NumberedDocumentMixin, models.Model):
    """إيصال تحصيل من عميل — يخفّض الذمم المدينة (حساب 1100) عبر الخزينة."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="customer_receipts",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="customer_receipts",
    )
    customer = models.ForeignKey(
        "partners.Customer",
        on_delete=models.PROTECT,
        verbose_name="العميل",
        related_name="receipts",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="customer_receipts",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="customer_receipt",
    )
    number = models.CharField("رقم الإيصال", max_length=32)
    receipt_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    # بند ٣٨: عملة القبض وسعره وقيمته الأجنبية. القبض بعملة أجنبية كان
    # يُرفض «حقل غير معروف» لأن المستند لا يوصف بعملته، فيُقيَّد كل قبض
    # بالعملة الأساسية وحده ولا يمكن تسجيل نقد استُلم بالدولار. `amount`
    # يبقى القيمة بالأساسي (أساس كل التقارير والقيود)، وهذه الحقول تصف
    # النقد المستلم نفسه. فرق العملة المحقق عند سداد فاتورة أجنبية يُحسب
    # كما كان من عملة الفاتورة وسعر يوم التحصيل (settled_invoice_fx).
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عملة القبض",
        related_name="customer_receipts",
    )
    exchange_rate = models.DecimalField(
        "سعر الصرف",
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
    )
    amount_fc = models.DecimalField(
        "المبلغ بعملة القبض",
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )
    # جزء المستحق الأصلي بالأساسي الذي أُقفل فعلًا (يختلف عن النقد
    # المحصّل عند سداد فاتورة أجنبية بفرق عملة محقق). فارغ = amount.
    settled_base = models.DecimalField("المسدد من المستحق الأصلي", null=True, blank=True, **MONEY)
    # BUG-046: جزء القيمة الدفترية (بعد إعادة التقييم) الذي أُقفل فعلًا —
    # نظير settled_carrying في دفعة المورّد؛ كشف العميل يخصم هذه القيمة
    # عند غياب رابط القيد، لا القيمة الأصلية.
    settled_carrying = models.DecimalField("المسدد من القيمة الدفترية", null=True, blank=True, **MONEY)
    notes = models.TextField("ملاحظات", blank=True)
    # مفتاح طلب اختياري: يحمي إعادة إرسال POST من إنشاء إيصال وحركة خزينة ثانية.
    idempotency_key = models.CharField("مفتاح عدم التكرار", max_length=64, blank=True, default="")
    idempotency_payload_hash = models.CharField(max_length=64, blank=True, default="", editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    # حالة المستند: عكس الإيصال من مساره يجعل قيده وقيد العكس محفوظين
    # ويصبغ الإيصال REVERSED، فلا يبقى إيصال قائم بلا أثر محاسبي.
    status = models.CharField("الحالة", max_length=16, choices=Status.choices, default=Status.POSTED)
    reversal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversed_customer_receipts",
        verbose_name="قيد العكس",
    )

    class Meta:
        verbose_name = "إيصال تحصيل"
        verbose_name_plural = "إيصالات التحصيل"
        unique_together = [("company", "number")]
        ordering = ["-receipt_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "idempotency_key"),
                condition=~models.Q(idempotency_key=""),
                name="uq_customer_receipt_idempotency_key",
            )
        ]

    def __str__(self):
        return f"{self.number} — {self.amount}"


class StockTransfer(NumberedDocumentMixin, models.Model):
    """تحويل مخزون بين فرعين — ينقل الكمية والتكلفة معًا، بلا قيد (نفس الشركة).

    مساران:
    - خطوة واحدة (القديم): ترحيل مباشر DRAFT ← POSTED، الكمية تصل
      فرع الوجهة فورًا. يبقى كما هو (ومناسب داخل الفرع بين مخزنين).
    - خطوتان: شحن DRAFT ← IN_TRANSIT (الكمية تخرج من المصدر إلى
      مخزن عابر «في الطريق» تابع لفرع الوجهة، ظاهرة في تقارير
      المخزون كمخزون عابر لا متاح للبيع) ثم استلام مؤكد من الوجهة
      (StockTransferReceipt) كليًا أو جزئيًا؛ النقص عند الإغلاق
      يُسجَّل فرقًا مُعلَّمًا (has_discrepancy) ويبقى في المخزن
      العابر — لا يُمتص بصمت أبدًا.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل (خطوة واحدة)"
        IN_TRANSIT = "IN_TRANSIT", "مشحون — في الطريق"
        PARTIALLY_RECEIVED = "PARTIALLY_RECEIVED", "مستلم جزئيًا"
        RECEIVED = "RECEIVED", "مستلم بالكامل"
        RECEIVED_WITH_DISCREPANCY = "RECEIVED_WITH_DISCREPANCY", "مستلم مع فرق (نقص مُسجَّل)"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="stock_transfers",
    )
    from_branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="من فرع",
        related_name="transfers_out",
    )
    to_branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="إلى فرع",
        related_name="transfers_in",
    )
    number = models.CharField("رقم التحويل", max_length=32, blank=True, default="")
    transfer_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=32,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    # مخزنا المصدر والوجهة (اختياريان — المفقود يُحلّ إلى الافتراضي
    # لكل فرع عند الترحيل/الشحن كما كان). يُحفظان على المستند حتى
    # يعرف الاستلام (الخطوة الثانية) وجهته دون إعادة إدخال.
    from_warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="من مخزن",
        related_name="stock_transfers_out",
    )
    to_warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="إلى مخزن",
        related_name="stock_transfers_in",
    )
    # المخزن العابر الذي استقرت فيه الكمية المشحونة (مسار الخطوتين)
    # — يُضبط عند الشحن، ويبقى مرجعًا لما لم يُستلم بعد.
    transit_warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المخزن العابر (في الطريق)",
        related_name="stock_transfers_in_transit",
    )
    shipped_date = models.DateField("تاريخ الشحن", null=True, blank=True)
    # علم فرق: أُغلق الاستلام بنقص عن المشحون — النقص باقٍ في
    # المخزن العابر ومُسجَّل على بنود الاستلام، لا يُمتص بصمت.
    has_discrepancy = models.BooleanField("يوجد فرق استلام (نقص)", default=False)
    # مستند العكس المرتبط: العكس تحويل مستقل برقمه وحركته وقيده، يشير
    # للأصل هنا فلا يُعكس الأصل مرتين (نفس نموذج عكس التسوية M-089).
    reversal_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عكس التحويل",
        related_name="reversals",
    )
    reversal_reason = models.CharField("سبب العكس", max_length=255, blank=True, default="")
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
        verbose_name = "تحويل مخزون"
        verbose_name_plural = "تحويلات المخزون"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_stocktransfer_company_number",
            ),
            # تحويل واحد يُعكس مرة واحدة — قيد قاعدة لا فحص خدمة فقط.
            models.UniqueConstraint(
                fields=["reversal_of"],
                condition=models.Q(reversal_of__isnull=False),
                name="uq_retail_stocktransfer_reversal_once",
            ),
        ]
        ordering = ["-transfer_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.from_branch.name} ← {self.to_branch.name}"


class StockTransferLine(models.Model):
    transfer = models.ForeignKey(
        StockTransfer,
        on_delete=models.CASCADE,
        verbose_name="التحويل",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="transfer_lines",
    )
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة المنقولة", max_digits=14, decimal_places=4, default=Decimal("0"))
    # التشغيلة المنقولة (اختياري — افتراضيًا بأقدم صلاحية أولًا)؛
    # والسيريالات المنقولة (إلزامية لمنتج متتبع بالسيريال).
    batch = models.ForeignKey(
        "ProductBatch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="transfer_lines",
    )
    serial_numbers = models.JSONField(
        "أرقام السيريال المنقولة",
        default=list,
        blank=True,
    )
    # مسار الخطوتين: المشحون فعليًا والمستلم تراكميًا حتى الآن —
    # الفرق بينهما هو ما زال في الطريق (أو النقص المُسجَّل عند الإغلاق).
    shipped_quantity = models.DecimalField("الكمية المشحونة", max_digits=14, decimal_places=3, default=Decimal("0"))
    received_quantity = models.DecimalField(
        "الكمية المستلمة (تراكمي)", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    # التشغيلات المشحونة فعليًا [{batch_number, expiry_date, quantity,
    # received_quantity}] — تُخصم من المصدر عند الشحن ولا تُضاف
    # للوجهة إلا عند تأكيد الاستلام، فلا تُباع قبل وصولها.
    shipped_batches = models.JSONField("التشغيلات المشحونة", default=list, blank=True)
    # السيريالات التي أكدت الوجهة استلامها حتى الآن (تراكمي).
    received_serial_numbers = models.JSONField("أرقام السيريال المستلمة", default=list, blank=True)

    class Meta:
        verbose_name = "بند تحويل مخزون"
        verbose_name_plural = "بنود تحويلات المخزون"

    @property
    def in_transit_quantity(self) -> Decimal:
        """المشحون ولم يُستلم بعد (في الطريق أو نقص مُسجَّل)."""
        return self.shipped_quantity - self.received_quantity


class StockAdjustment(NumberedDocumentMixin, models.Model):
    """تسوية/جرد مخزون — زيادة أو عجز عن الرصيد الدفتري، مع قيد للفرق."""

    class Reason(models.TextChoices):
        """تصنيف سبب الفرق.

        كل عجز كان يُقيَّد على 5200 فروقات جرد والسبب نص حر، فلا يمكن
        فصل التلف عن عجز الجرد في التقارير. التصنيف حقل صريح على المستند
        (ويظهر في بيان القيد وسجل التدقيق) فتُفلتر به التقارير.
        """

        COUNT = "COUNT", "عجز/فائض جرد"
        DAMAGE = "DAMAGE", "تلف"
        LOSS = "LOSS", "فاقد/سرقة"
        CORRECTION = "CORRECTION", "تصحيح خطأ تسجيل"
        OTHER = "OTHER", "أخرى"

    class Kind(models.TextChoices):
        COUNT = "COUNT", "جرد (مطابقة بالفعلي)"
        ADJUSTMENT = "ADJUSTMENT", "تسوية يدوية"
        # تسوية تلف: بضاعة تالفة تُشطب من المخزون. بلا هذا النوع كان
        # التلف يُسجَّل «عجز جرد» فيختلط بفروقات العدّ في التقارير.
        DAMAGE = "DAMAGE", "تلف"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="stock_adjustments",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="stock_adjustments",
    )
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices, default=Kind.COUNT)
    # سبب مصنّف للفرق: تلف/فاقد/عجز جرد/تصحيح — للتقارير لا للنص الحر.
    reason_kind = models.CharField(
        "سبب الفرق",
        max_length=12,
        choices=Reason.choices,
        default=Reason.CORRECTION,
    )
    # مخزن التسوية: بعجزه يُخصم من هذا المخزن وحده ويُرفض إن لم يكفِ رصيده.
    # بلا تحديد فالجرد على مستوى الفرع (عجز يوزَّع على مخازنه) — السلوك القائم.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مخزن التسوية",
        related_name="stock_adjustments",
    )
    number = models.CharField("رقم التسوية", max_length=32, blank=True, default="")
    adjustment_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="stock_adjustment",
    )
    # مستند العكس المرتبط (M-089): العكس مستند مستقل برقمه وقيده،
    # ويشير للأصل هنا فلا يُعكس الأصل مرتين.
    reversal_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="عكس التسوية",
        related_name="reversals",
    )
    reversal_reason = models.CharField("سبب العكس", max_length=255, blank=True, default="")
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    # الحقول التي لا تتغيّر بعد الترحيل: تغييرها يفصل المستند عن قيده
    # ومخزونه (تسوية مرحّلة انتقلت لفرع آخر تختفي عن فرعها الأصلي).
    _IMMUTABLE_WHEN_POSTED = ("branch_id", "adjustment_date", "kind", "reason_kind", "warehouse_id")

    def save(self, *args, **kwargs):
        if self.pk is not None:
            stored = type(self).objects.filter(pk=self.pk).values("status", *self._IMMUTABLE_WHEN_POSTED).first()
            if stored is not None and stored["status"] != self.Status.DRAFT:
                changed = [field for field in self._IMMUTABLE_WHEN_POSTED if stored[field] != getattr(self, field)]
                if changed:
                    raise ValueError(
                        f"تسوية {self.number or self.pk} مرحّلة/معكوسة — لا يمكن تغيير الفرع أو التاريخ "
                        "أو النوع أو السبب أو المخزن بعد الترحيل. اعكس التسوية وأنشئ تسوية جديدة."
                    )
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = "تسوية مخزون"
        verbose_name_plural = "تسويات المخزون"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_stockadjustment_company_number",
            ),
            # تسوية واحدة تُعكس مرة واحدة — قيد قاعدة لا فحص خدمة فقط.
            models.UniqueConstraint(
                fields=["reversal_of"],
                condition=models.Q(reversal_of__isnull=False),
                name="uq_retail_stockadjustment_reversal_once",
            ),
        ]
        ordering = ["-adjustment_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.get_kind_display()}"


class StockAdjustmentLine(models.Model):
    adjustment = models.ForeignKey(
        StockAdjustment,
        on_delete=models.CASCADE,
        verbose_name="التسوية",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="adjustment_lines",
    )
    system_quantity = models.DecimalField("الكمية الدفترية", max_digits=14, decimal_places=3)
    counted_quantity = models.DecimalField("الكمية الفعلية", max_digits=14, decimal_places=3)
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=14, decimal_places=4, default=Decimal("0"))
    # التشغيلة التي يخصها هذا البند (اختياري — لجرد منتج متتبع بالتشغيلة
    # على مستوى التشغيلة؛ عندها يُضبط رصيد التشغيلة على المعدود).
    batch = models.ForeignKey(
        "ProductBatch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="adjustment_lines",
    )

    # المخزن الذي طُبِّق عليه الفرق فعلًا — يلزم لعكس الزيادة بدقة:
    # مستند واحد قد يحمل سطرين لنفس الصنف في مخزنين، والمصدر وحده لا
    # يفصل بينهما.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مخزن التطبيق",
        related_name="adjustment_lines",
    )
    # تفصيل الشرائح المستهلَكة عند ترحيل بند العجز — يُستخدم في العكس
    # الدقيق (M-089) فلا يرجع المخزون من أقدم طبقة.
    consumed_breakdown = models.JSONField("تفصيل شرائح العجز", default=list, blank=True)

    class Meta:
        verbose_name = "بند تسوية مخزون"
        verbose_name_plural = "بنود تسويات المخزون"

    def _assert_adjustment_is_draft(self):
        status = StockAdjustment.objects.filter(pk=self.adjustment_id).values_list("status", flat=True).first()
        if status is not None and status != StockAdjustment.Status.DRAFT:
            raise ValueError("بنود تسوية مرحّلة/معكوسة لا تُعدَّل — اعكس التسوية وأنشئ تسوية جديدة.")

    def save(self, *args, **kwargs):
        self._assert_adjustment_is_draft()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._assert_adjustment_is_draft()
        return super().delete(*args, **kwargs)

    @property
    def difference(self) -> Decimal:
        return self.counted_quantity - self.system_quantity

    @property
    def difference_value(self) -> Decimal:
        return (self.difference * self.unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class PosSession(models.Model):
    """جلسة نقطة بيع (وردية) — رصيد افتتاحي للدرج + إغلاق بمطابقة النقدية."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوحة"
        CLOSED = "CLOSED", "مغلقة"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="pos_sessions",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="pos_sessions",
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة",
        related_name="pos_sessions",
    )
    status = models.CharField(
        "الحالة",
        max_length=8,
        choices=Status.choices,
        default=Status.OPEN,
    )
    opening_balance = models.DecimalField("رصيد الدرج الافتتاحي", **MONEY, default=Decimal("0"))
    opened_at = models.DateTimeField("فُتحت في", auto_now_add=True)
    closed_at = models.DateTimeField("أُغلقت في", null=True, blank=True)
    counted_cash = models.DecimalField("النقدية المعدودة عند الإغلاق", **MONEY, null=True, blank=True)
    expected_cash = models.DecimalField("النقدية المتوقعة", **MONEY, null=True, blank=True)
    cash_difference = models.DecimalField("الفرق", **MONEY, null=True, blank=True)
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="فتحها",
        related_name="opened_pos_sessions",
    )
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أغلقها",
        related_name="closed_pos_sessions",
    )

    # لقطة تقرير Z وقت الإقفال: الأرقام كما أُقفلت الوردية. تُقرأ منها
    # تقارير الوردية بدل إعادة حسابها لاحقًا، فلا تتغير بعد عكس مستند
    # لاحق ولا تناقض الإقفال (M-038).
    z_report = models.JSONField("لقطة تقرير Z", default=dict, blank=True)

    class Meta:
        verbose_name = "جلسة نقطة بيع"
        verbose_name_plural = "جلسات نقاط البيع"
        ordering = ["-opened_at"]

    def __str__(self):
        return f"جلسة {self.pk} — {self.branch.name} ({self.get_status_display()})"


# ---------------------------------------------------------------------------
# الحزمة (ب): تتبع التشغيلة/السيريال، أذونات التسليم، الجرد الفعلي،
# وتخصيص إيصالات التحصيل على فواتير محددة.
# ---------------------------------------------------------------------------


class ProductBatch(NumberedDocumentMixin, models.Model):
    """تشغيلة (Batch) من منتج في فرع — كمية + تاريخ صلاحية.

    رصيد التشغيلة يُحدَّث في نفس معاملات حركات المخزون (استلام/بيع/
    مرتجع/تحويل/جرد)، فلا مسار مخزون ثانٍ. الصرف بأقدم صلاحية أولًا.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="product_batches",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="product_batches",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        verbose_name="المنتج",
        related_name="batches",
    )
    batch_number = models.CharField("رقم التشغيلة", max_length=64)
    expiry_date = models.DateField("تاريخ الصلاحية", null=True, blank=True)
    quantity = models.DecimalField("الكمية", max_digits=14, decimal_places=3, default=Decimal("0"))
    # تكلفة وحدة التشغيلة الفعلية (متوسط مرجح عند تكرار الاستلام بنفس
    # الرقم) — أساس قيمة فرق الجرد للتشغيلة، لا متوسط المنتج العام.
    unit_cost = models.DecimalField("تكلفة الوحدة", max_digits=14, decimal_places=4, default=Decimal("0"))
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تشغيلة منتج"
        verbose_name_plural = "تشغيلات المنتجات"
        unique_together = [("branch", "product", "batch_number")]
        ordering = ["expiry_date", "id"]

    def __str__(self):
        return f"{self.product.name} — {self.batch_number} ({self.quantity})"

    @property
    def is_expired(self) -> bool:
        return self.is_expired_on(None)

    def is_expired_on(self, on_date) -> bool:
        """منتهية الصلاحية بتاريخ مستند معيّن، لا بتاريخ اليوم.

        مستند مؤرخ قبل الانتهاء يبقى صحيحًا ولو أُدخل بعد انتهاء التشغيلة،
        ومستند مؤرخ بعده يُرفض ولو أُدخل قبل الانتهاء — تاريخ المستند هو
        ما يحكم الدفاتر والتقارير. بلا تاريخ (شاشة/معاينة) يُحكم باليوم.
        """
        if self.expiry_date is None:
            return False
        return self.expiry_date < (on_date or clock_today())


class ProductSerial(NumberedDocumentMixin, models.Model):
    """وحدة واحدة برقم سيريال فريد — لمنتج متتبع بالسيريال."""

    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "متاح"
        SOLD = "SOLD", "مباع"
        RETURNED = "RETURNED", "مرتجع للمورّد"
        # مشحون في تحويل مخزون بخطوتين ولم يُستلم بعد — غير متاح للبيع
        # في أي فرع حتى يؤكد فرع الوجهة الاستلام.
        IN_TRANSIT = "IN_TRANSIT", "في الطريق (تحويل لم يُستلم)"
        # تالف/مشطوب: خرج من المخزون بقيد شطب (مدين 5200 / دائن 1200).
        # كانت الوحدة التالفة تبقى AVAILABLE في المخزون بلا شطب ولا مصروف،
        # فتُحسب في الجرد وفي تقييم المخزون كأنها قابلة للبيع.
        DAMAGED = "DAMAGED", "تالف (مشطوب)"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="product_serials",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="product_serials",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        verbose_name="المنتج",
        related_name="serials",
    )
    batch = models.ForeignKey(
        ProductBatch,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="serials",
    )
    serial_number = models.CharField("رقم السيريال", max_length=128)
    status = models.CharField(
        "الحالة",
        max_length=16,
        choices=Status.choices,
        default=Status.AVAILABLE,
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "سيريال منتج"
        verbose_name_plural = "سيريالات المنتجات"
        unique_together = [("company", "serial_number")]
        ordering = ["serial_number"]

    def __str__(self):
        return f"{self.product.name} — {self.serial_number} ({self.get_status_display()})"


class InvoiceLineSerial(models.Model):
    """ربط بند فاتورة مبيعات بالسيريالات المباعة فيه.

    الحارس الوحيد لهذا الربط هو الخدمة، لا قاعدة البيانات: الفرادة هنا
    على (البند، السيريال)، فربط نفس السيريال ببندين ممكن نظريًا من
    استيراد أو سكربت أو إصلاح يدوي. ولا يصحّ قيد فريد على السيريال
    وحده لأن الجدول تاريخ لا يُحذف منه صف: عكس الفاتورة/مرتجع المبيعات
    يعيد السيريال AVAILABLE (`reverse_sales_invoice` و`return_serials`)
    فيبقى صف الربط القديم قائمًا، وإعادة بيع السيريال تُنشئ صفًا ثانيًا
    — فقيد فريد على السيريال يكسر مسار بيع ← عكس/مرتجع ← إعادة بيع.
    لذلك البيع المزدوج ممنوع في `validate_serials_for_sale`
    (`retail/tracking.py`): يقفل صف السيريال ويتحقق AVAILABLE والفرع
    والمنتج، و`sell_serials` تحوّله SOLD في نفس المعاملة الذرية، فلا
    بيع مزدوج من أي مسار خدمي. أي مسار جديد يربط سيريال ببند لازم
    يمرّ من `validate_serials_for_sale`.
    """

    invoice_line = models.ForeignKey(
        SalesInvoiceLine,
        on_delete=models.CASCADE,
        verbose_name="بند الفاتورة",
        related_name="serials",
    )
    serial = models.ForeignKey(
        ProductSerial,
        on_delete=models.PROTECT,
        verbose_name="السيريال",
        related_name="invoice_lines",
    )

    class Meta:
        verbose_name = "سيريال بند فاتورة"
        verbose_name_plural = "سيريالات بنود الفواتير"
        unique_together = [("invoice_line", "serial")]

    def __str__(self):
        return f"{self.invoice_line_id} — {self.serial.serial_number}"


class DeliveryNote(NumberedDocumentMixin, models.Model):
    """إذن تسليم من أمر بيع — ترحيله يخصم المخزون عبر محرك التكلفة.

    القيد عند الترحيل: مدين 1210 «بضاعة مسلّمة لم تُفوتر» / دائن 1200
    «المخزون» بتكلفة الكمية المسلَّمة؛ وعند ترحيل فاتورة الأمر لاحقًا
    تُؤخذ تكلفة الجزء المسلَّم من 1210 بدل 1200 (فلا خصم مرتين).
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        CANCELLED = "CANCELLED", "ملغي"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="delivery_notes",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="delivery_notes",
    )
    sales_order = models.ForeignKey(
        SalesOrder,
        on_delete=models.PROTECT,
        verbose_name="أمر البيع",
        related_name="delivery_notes",
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="مستودع الصرف",
        related_name="delivery_notes",
    )
    number = models.CharField("رقم الإذن", max_length=32, blank=True, default="")
    delivery_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="delivery_note",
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
        verbose_name = "إذن تسليم"
        verbose_name_plural = "أذونات التسليم"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_deliverynote_company_number",
            ),
        ]
        ordering = ["-delivery_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.sales_order.number}"


class DeliveryNoteLine(models.Model):
    delivery_note = models.ForeignKey(
        DeliveryNote,
        on_delete=models.CASCADE,
        verbose_name="إذن التسليم",
        related_name="lines",
    )
    order_line = models.ForeignKey(
        SalesOrderLine,
        on_delete=models.PROTECT,
        verbose_name="بند الأمر",
        related_name="delivery_lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="delivery_lines",
    )
    quantity = models.DecimalField("الكمية المُسلَّمة", max_digits=14, decimal_places=3)
    # التشغيلة والسيريالات المُسلَّمة (لمنتج متتبع) — تُملأ عند الإنشاء.
    batch = models.ForeignKey(
        ProductBatch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="delivery_lines",
    )
    serial_numbers = models.JSONField("أرقام السيريال المُسلَّمة", default=list, blank=True)
    unit_cost = models.DecimalField("تكلفة الوحدة الفعلية", max_digits=14, decimal_places=4, default=Decimal("0"))
    # الإجمالي الفعلي كما خرج من محرك التكلفة؛ لا يُعاد تكوينه من
    # تكلفة وحدة مقربة لأربع خانات (1000 × 0.1000 ≠ 100.03).
    total_cost = models.DecimalField("إجمالي تكلفة التسليم الفعلية", **MONEY, default=Decimal("0"))
    layer_breakdown = models.JSONField("تفصيل طبقات التكلفة المستهلَكة", default=list, blank=True)

    class Meta:
        verbose_name = "بند إذن تسليم"
        verbose_name_plural = "بنود أذونات التسليم"

    def save(self, *args, **kwargs):
        # المنتج مشتق دائمًا من بند الأمر: اختلافه يعني خروج بضاعة
        # غير التي ستُفوتر محاسبيًا، فيُرفض ولا يُصحَّح بصمت.
        if self.order_line_id:
            expected_product_id = self.order_line.product_id
            if self.product_id and self.product_id != expected_product_id:
                raise ValidationError("منتج بند التسليم يجب أن يكون منتج بند أمر البيع نفسه.")
            self.product_id = expected_product_id
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.product.name} × {self.quantity}"


class StockCountSession(NumberedDocumentMixin, models.Model):
    """جلسة جرد فعلي — عدّ أعمى ثم مراجعة ثم اعتماد.

    - العدّ أعمى: الكمية الدفترية تُلتقط عند البدء ولا تُعرض على العادّ.
    - الاعتماد ينشئ تسوية مخزون (COUNT) ويرحّلها عبر المسار القائم
      نفسه (post_stock_adjustment) — لا كتابة مباشرة على الأرصدة.
    - جلسة مفتوحة (عدّ/مراجعة) تقفل منتجاتها في الفرع عن التسويات الأخرى.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        COUNTING = "COUNTING", "جارٍ العدّ"
        REVIEW = "REVIEW", "بانتظار المراجعة"
        APPROVED = "APPROVED", "معتمد"
        CANCELLED = "CANCELLED", "ملغي"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="stock_count_sessions",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="stock_count_sessions",
    )
    # بند ٢٣: جرد مخزن بعينه بدل جرد الفرع كله. اختياري: بلا مخزن تبقى
    # الجلسة على مستوى الفرع (مجموع مخازنه) كما هي.
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="المخزن (اختياري)",
        related_name="count_sessions",
    )
    number = models.CharField("رقم الجلسة", max_length=32, blank=True, default="")
    count_date = models.DateField("التاريخ")
    status = models.CharField(
        "الحالة",
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    adjustment = models.OneToOneField(
        StockAdjustment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="التسوية الناتجة",
        related_name="count_session",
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
        verbose_name = "جلسة جرد"
        verbose_name_plural = "جلسات الجرد"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_stockcountsession_company_number",
            ),
        ]
        ordering = ["-count_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.branch.name} ({self.get_status_display()})"


class StockCountLine(models.Model):
    session = models.ForeignKey(
        StockCountSession,
        on_delete=models.CASCADE,
        verbose_name="الجلسة",
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="count_lines",
    )
    batch = models.ForeignKey(
        ProductBatch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="التشغيلة",
        related_name="count_lines",
    )
    system_quantity = models.DecimalField(
        "الكمية الدفترية (لقطة البدء)", max_digits=14, decimal_places=3, default=Decimal("0")
    )
    counted_quantity = models.DecimalField("الكمية المعدودة", max_digits=14, decimal_places=3, null=True, blank=True)

    class Meta:
        verbose_name = "بند جرد"
        verbose_name_plural = "بنود الجرد"
        unique_together = [("session", "product", "batch")]

    @property
    def difference(self):
        if self.counted_quantity is None:
            return None
        return self.counted_quantity - self.system_quantity

    def __str__(self):
        return f"{self.product.name} — {self.counted_quantity}/{self.system_quantity}"


class ReceiptAllocation(models.Model):
    """تخصيص مخزَّن: جزء من إيصال تحصيل يسدد فاتورة مبيعات محددة.

    مجموع تخصيصات الإيصال الواحد يجب أن يساوي مبلغ الإيصال تمامًا —
    فلا جزء من الإيصال بلا تخصيص ولا تخصيص بلا إيصال. الإيصالات بلا
    تخصيصات (القديمة) تظل تُوزَّع FIFO للعرض فقط كما كانت.
    """

    receipt = models.ForeignKey(
        CustomerReceipt,
        on_delete=models.CASCADE,
        verbose_name="الإيصال",
        related_name="allocations",
    )
    invoice = models.ForeignKey(
        SalesInvoice,
        on_delete=models.PROTECT,
        verbose_name="الفاتورة",
        related_name="receipt_allocations",
    )
    amount = models.DecimalField("المبلغ المخصص", **MONEY)
    amount_fc = models.DecimalField("المبلغ الأجنبي المسدد", null=True, blank=True, **MONEY)
    settled_base = models.DecimalField("المسدد من المستحق الأصلي", null=True, blank=True, **MONEY)
    # القيمة الدفترية للجزء المسدد (بعد إعادة التقييم)؛ الفرق عن
    # settled_base هو نصيب التخصيص من فروق إعادة التقييم، ويُطرح من
    # الفرق التراكمي عند حساب القيمة الدفترية للمتبقي.
    carrying_settled = models.DecimalField("القيمة الدفترية المسددة", null=True, blank=True, **MONEY)

    class Meta:
        verbose_name = "تخصيص إيصال"
        verbose_name_plural = "تخصيصات الإيصالات"
        unique_together = [("receipt", "invoice")]

    def __str__(self):
        return f"{self.receipt.number} ← {self.invoice.number}: {self.amount}"


# ---------------------------------------------------------------------------
# تقييم المخزون بصافي القيمة البيعية (NRV) + استلام تحويل المخزون
# ---------------------------------------------------------------------------


class InventoryValuationAssessment(NumberedDocumentMixin, models.Model):
    """تقييم مخزون منتج بصافي القيمة البيعية (NRV) مع تخفيض دفتري بقيد.

    الترحيل: طبقات التكلفة (FIFO) أو متوسط التكلفة (AVG) الأعلى من
    NRV تُخفَّض إلى NRV فتُحسب تكلفة البضاعة المباعة لاحقًا بالقيمة
    المخفَّضة، والقيد مدين 5200 «فروقات جرد المخزون» / دائن 1200
    «المخزون» بمبلغ التخفيض. المخزن فارغ = كل مخازن الفرع.
    لقطة ما قبل التخفيض (snapshot) تحفظ تكلفة كل طبقة/متوسط وكميته
    حتى يعيد العكس القيم بالضبط — ويُرفض العكس إن صُرف جزء من
    الكمية المخفَّضة أو تغيّرت التكلفة بعدها (لا عكس تقريبي).
    منتج بالتكلفة المعيارية (STD) يُرفض: تكلفته ثابتة على مستوى
    المنتج لا الفرع، وتخفيضها هنا يمس كل الفروع.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "مسودة"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="nrv_assessments",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.CASCADE,
        verbose_name="الفرع",
        related_name="nrv_assessments",
    )
    warehouse = models.ForeignKey(
        "warehouses.Warehouse",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المخزن (فارغ = كل مخازن الفرع)",
        related_name="nrv_assessments",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        verbose_name="المنتج",
        related_name="nrv_assessments",
    )
    # تقييم وحدة بعينها (سيارات ٤): سيريال محدد يُخفَّض وحده، فسيارة
    # متضررة لا تظلم سليمة من الموديل نفسه ولا تبقى مضخمة بترك الكل.
    serial = models.ForeignKey(
        "retail.ProductSerial",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="السيريال المقيَّم بعينه",
        related_name="nrv_assessments",
    )
    number = models.CharField("رقم التقييم", max_length=32, blank=True, default="")
    assessment_date = models.DateField("تاريخ التقييم")
    nrv_per_unit = models.DecimalField("صافي القيمة البيعية للوحدة", max_digits=14, decimal_places=4)
    # لقطة الترحيل: الكمية والقيمة الدفترية قبل/بعد ومبلغ التخفيض.
    quantity = models.DecimalField("الكمية المقيَّمة", max_digits=14, decimal_places=3, default=Decimal("0"))
    book_value_before = models.DecimalField("القيمة الدفترية قبل التخفيض", **MONEY, default=Decimal("0"))
    book_value_after = models.DecimalField("القيمة الدفترية بعد التخفيض", **MONEY, default=Decimal("0"))
    adjustment_amount = models.DecimalField("مبلغ التخفيض", **MONEY, default=Decimal("0"))
    # لقطة الطبقات/المتوسطات قبل التخفيض لعكس دقيق (انظر costing).
    snapshot = models.JSONField("لقطة ما قبل التخفيض", default=dict, blank=True)
    status = models.CharField("الحالة", max_length=10, choices=Status.choices, default=Status.DRAFT)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد التخفيض",
        related_name="nrv_assessment",
    )
    reversal_journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد العكس",
        related_name="nrv_assessment_reversal",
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
        verbose_name = "تقييم مخزون (NRV)"
        verbose_name_plural = "تقييمات المخزون (NRV)"
        constraints = [
            # المسودة بلا رقم: الفهرس الجزئي يحمي التسلسل ويسمح بعدة مسودات.
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~models.Q(number=""),
                name="uq_retail_nrv_company_number",
            ),
        ]
        ordering = ["-assessment_date", "-id"]

    def __str__(self):
        return f"{self.number} — {self.product.name}: NRV {self.nrv_per_unit}"


class StockTransferReceipt(NumberedDocumentMixin, models.Model):
    """استلام تحويل مخزون — تأكيد فرع الوجهة لما وصله فعلًا (خطوة ثانية).

    كل استلام ينقل الكمية المؤكدة من المخزن العابر إلى مخزن الوجهة
    بتكلفتها المشحونة. الاستلام الجزئي مسموح ويُبقي الباقي في
    الطريق؛ وإغلاق التحويل (close_transfer) بنقص يُسجّل الفرق على
    البنود ويعلّم التحويل has_discrepancy — والنقص نفسه يبقى في
    المخزن العابر ظاهرًا في التقارير، لا يُشطب ولا يُمتص بصمت.
    الاستلام الزائد عن المشحون يُرفض صراحة.
    """

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="stock_transfer_receipts",
    )
    transfer = models.ForeignKey(
        StockTransfer,
        on_delete=models.PROTECT,
        verbose_name="التحويل",
        related_name="receipts",
    )
    number = models.CharField("رقم الاستلام", max_length=32)
    receipt_date = models.DateField("تاريخ الاستلام")
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="المستلِم",
        related_name="stock_transfer_receipts_received",
    )
    received_by_name = models.CharField("اسم المستلِم", max_length=128, blank=True)
    close_transfer = models.BooleanField("إغلاق التحويل بهذا الاستلام (تسجيل أي نقص فرقًا)", default=False)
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
        verbose_name = "استلام تحويل مخزون"
        verbose_name_plural = "استلامات تحويلات المخزون"
        unique_together = [("company", "number")]
        ordering = ["-receipt_date", "-id"]

    def __str__(self):
        return f"{self.number} — تحويل {self.transfer.number}"


class StockTransferReceiptLine(models.Model):
    receipt = models.ForeignKey(
        StockTransferReceipt,
        on_delete=models.CASCADE,
        verbose_name="الاستلام",
        related_name="lines",
    )
    transfer_line = models.ForeignKey(
        StockTransferLine,
        on_delete=models.PROTECT,
        verbose_name="بند التحويل",
        related_name="receipt_lines",
    )
    quantity_received = models.DecimalField("الكمية المستلمة في هذا الاستلام", max_digits=14, decimal_places=3)
    # لقطة بعد هذا الاستلام: التراكمي المستلم والنقص المتبقي عن
    # المشحون — الفرق موثّق على المستند نفسه لا مشتق فقط.
    cumulative_received = models.DecimalField(
        "المستلم تراكميًا بعد هذا الاستلام",
        max_digits=14,
        decimal_places=3,
        default=Decimal("0"),
    )
    shortage_quantity = models.DecimalField(
        "النقص المتبقي عن المشحون",
        max_digits=14,
        decimal_places=3,
        default=Decimal("0"),
    )
    serial_numbers = models.JSONField("أرقام السيريال المستلمة", default=list, blank=True)

    class Meta:
        verbose_name = "بند استلام تحويل مخزون"
        verbose_name_plural = "بنود استلامات تحويلات المخزون"


class CustomerAdvance(NumberedDocumentMixin, models.Model):
    """دفعة مقدمة من عميل قبل وجود فاتورة — التزام إيراد مقدم (2140).

    مستند مستقل: النقدية مدين مقابل التزام الإيراد المقدم دائن،
    ولا يمس ذمم العميل (1100) ولا الإيراد.

    ثلاث طرق لتصفية الالتزام، لكل منها قيده وربطه المحاسبي:
    - تخصيص على فاتورة (CustomerAdvanceAllocation): مدين 2140 /
      دائن 1100 — يسدّد ذمة الفاتورة بلا إيراد جديد. يُستهلك تلقائيًا
      على أقدم فاتورة آجلة عند ترحيلها، أو يدويًا على فاتورة محددة.
    - اعتراف بإيراد بلا فاتورة (CustomerAdvanceRecognition): مدين
      2140 / دائن الإيراد — قرار محاسبي لصلاحية أعلى.
    - رد جزئي/كلي للعميل (CustomerAdvanceRefund): مدين 2140 /
      دائن الخزينة.
    والرصيد المتبقي = المبلغ − المعترف به − المخصص − المردود.
    """

    class Status(models.TextChoices):
        OPEN = "OPEN", "مفتوحة"
        PARTIALLY_RECOGNIZED = "PARTIALLY_RECOGNIZED", "معترف بها جزئيًا"
        RECOGNIZED = "RECOGNIZED", "معترف بها بالكامل"
        PARTIALLY_ALLOCATED = "PARTIALLY_ALLOCATED", "مخصصة جزئيًا على فواتير"
        # ALLOCATED: استُهلكت بالكامل على فواتير (مع اعتراف جزئي أو بلا
        # اعتراف) — عمودا recognized_amount وallocated_amount يبيّنان
        # التوزيع، والحالة تصف الاستهلاك لا مصدره.
        ALLOCATED = "ALLOCATED", "مخصصة بالكامل على فواتير"
        PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED", "مردود منها جزئيًا"
        REFUNDED = "REFUNDED", "مردودة بالكامل"
        REVERSED = "REVERSED", "معكوسة"

    company = models.ForeignKey(
        "core.Company", on_delete=models.CASCADE, verbose_name="الشركة", related_name="customer_advances"
    )
    branch = models.ForeignKey(
        "core.Branch", on_delete=models.CASCADE, verbose_name="الفرع", related_name="customer_advances"
    )
    customer = models.ForeignKey(
        "partners.Customer", on_delete=models.PROTECT, verbose_name="العميل", related_name="advances"
    )
    # عقد الخدمة الذي تخصه الدفعة المقدمة (اختياري): مقدمة عقد لا تُستهلك
    # تلقائيًا على فاتورة عقد آخر — التخصيص التلقائي داخل العقد وحده،
    # وما خرج عنه يحتاج تخصيصًا صريحًا بقرار محاسب (MH-008).
    contract = models.ForeignKey(
        "services.ServiceContract",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="عقد الخدمة",
        related_name="customer_advances",
    )
    # فارغ = دفعة مصدرها شيك وارد مؤجل: الورقة في الدرج لا في خزينة،
    # فالالتزام (2140) يقابله أوراق قبض (1125) لا نقد. الربط بالخزينة يبقى
    # إلزاميًا في كل مسار قبض نقدي/بنكي (create_customer_advance).
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الخزينة/البنك",
        related_name="customer_advances",
    )
    # حساب الدليل الذي يُرحَّل عليه هذا الطرف (الأصل/الخصم). فارغ =
    # جذر الشجرة (2140) كما كان قبل وجود الحقل، فلا يتغير أي سجل قديم.
    ledger_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب الدليل",
        related_name="customer_advance_ledger_accounts",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="customer_advance",
    )
    # الإيصال الذي وُلدت منه هذه الدفعة (رصيد دائن غير موزَّع): بلا الربط
    # كان عكس الإيصال يترك الدفعة OPEN قابلة للاستهلاك بفلوس اترجعت.
    source_receipt = models.ForeignKey(
        "retail.CustomerReceipt",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="الإيصال المصدر",
        related_name="advances",
    )
    # مرتجع البيع الذي وُلدت منه هذه الدفعة: زائد مرتجع على فاتورة مسدّدة
    # (إشعار دائن بلا رد نقدي) التزام مقدمة (2140) في قيد المرتجع نفسه.
    # المستند هنا يجعل الالتزام مرئيًا في شاشة الدفعات المقدمة وقابلًا
    # للتخصيص والرد كأي مقدمة. فارغ في كل الدفعات الأخرى (قبض، شيك، إيصال).
    source_sales_return = models.ForeignKey(
        "retail.SalesReturn",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="مرتجع البيع المصدر",
        related_name="customer_advances",
    )
    number = models.CharField("رقم الدفعة المقدمة", max_length=32)
    advance_date = models.DateField("التاريخ")
    amount = models.DecimalField("المبلغ", **MONEY)
    # ضريبة المخرجات على الدفعة المقدمة: تُستحق يوم القبض لا يوم الفاتورة —
    # قانون ٦٧/٢٠١٦ م.١ (يعد بيعًا «أداء ثمن السلعة أو مقابل الخدمة سواء كان
    # كله أو بعضه») + م.٥ (تستحق الضريبة بتحقق واقعة البيع)، واللائحة ٦٦/٢٠١٧
    # م.١٠/١ (القيمة = المدفوع فعلًا). المقبوض شامل للضريبة، فيُقيَّد منه
    # صافيه في 2140 وضريبته في 2100 بتاريخ القبض. صفر = دفعة بلا ضريبة
    # (السلوك القديم، وكل السجلات السابقة للهجرة).
    tax_rate = models.DecimalField("نسبة ضريبة المخرجات %", max_digits=5, decimal_places=2, default=Decimal("0"))
    tax_amount = models.DecimalField("ضريبة المخرجات المستحقة", default=Decimal("0"), **MONEY)
    recognized_amount = models.DecimalField("المعترف به إيرادًا", default=Decimal("0"), **MONEY)
    allocated_amount = models.DecimalField("المخصص على فواتير", default=Decimal("0"), **MONEY)
    refunded_amount = models.DecimalField("المردود للعميل", default=Decimal("0"), **MONEY)
    # قفل الاستهلاك التلقائي: مفتوح = الدفعة كلها خارج التخصيص التلقائي
    # عند ترحيل الفواتير حتى يُقفل المفتاح. التخصيص اليدوي وحده لا يخرج
    # الدفعة: يستثني مبلغه فقط (allocated_amount)، والباقي يظل مؤهلًا.
    lock_auto_allocation = models.BooleanField("قفل التخصيص التلقائي", default=False)
    # مدة الخدمة التي تخصها الدفعة المقدمة (بند ٢٢/٢٦): بوجودها يُولَّد جدول
    # إطفاء شهري، ويُعترف بالإيراد سطرًا سطرًا بدل تصفير 2140 يوم القبض.
    # مستند قديم بلا مدة يبقى على مساره القديم (اعتراف مباشر).
    service_start_date = models.DateField("بداية مدة الخدمة", null=True, blank=True)
    service_months = models.PositiveSmallIntegerField("عدد شهور الخدمة", null=True, blank=True)
    status = models.CharField("الحالة", max_length=24, choices=Status.choices, default=Status.OPEN)
    # بند ٢٧: مفتاح عدم التكرار. ضغطة مزدوجة أو إعادة محاولة بعد انقطاع
    # كانت تنشئ سلفتين وحركتي خزينة لنفس القبض. المفتاح فريد داخل الشركة
    # (ولا يُشترط: المستندات القديمة والإنشاء اليدوي بلا مفتاح).
    idempotency_key = models.CharField("مفتاح عدم التكرار", max_length=64, blank=True, default="")
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "دفعة مقدمة من عميل"
        verbose_name_plural = "الدفعات المقدمة من العملاء"
        unique_together = [("company", "number")]
        ordering = ["-advance_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=("company", "idempotency_key"),
                condition=~models.Q(idempotency_key=""),
                name="uq_customer_advance_idempotency_key",
            )
        ]

    def __str__(self):
        return f"{self.number} — {self.amount}"

    @property
    def remaining_amount(self):
        return self.amount - self.recognized_amount - self.allocated_amount - self.refunded_amount

    @property
    def net_unconsumed_amount(self):
        """المتبقي الصافي غير المستهلك — رقم العرض لا أساس حساب.

        `remaining_amount` إجمالي ومسارات ضريبة الدفعة تقرأه كذلك، والاعتراف
        بالإيراد يستهلك الصافي وحده، فبعد إطفاء الجدول كاملًا يبقى فيه
        ضريبة الدفعة ظاهرة كأنها متبقٍّ. هذا الحقل يعيد الصافي غير المستهلك
        مُعادًا إلى إجماليه بنسبة الدفعة (نفس `advance_refundable`)، فيساوي
        صفرًا عند الإطفاء الكامل والإجمالي قبل أي استهلاك.
        """
        from retail.services import advance_refundable

        return advance_refundable(self)

    @property
    def net_amount(self):
        """المبلغ بلا ضريبة المخرجات — رصيد الالتزام الصافي في 2140."""
        return self.amount - self.tax_amount


class CustomerAdvanceRecognition(models.Model):
    """اعتراف بإيراد من دفعة مقدمة: مدين 2140 / دائن حساب الإيراد."""

    advance = models.ForeignKey(
        CustomerAdvance, on_delete=models.PROTECT, verbose_name="الدفعة المقدمة", related_name="recognitions"
    )
    amount = models.DecimalField("المبلغ", **MONEY)
    recognition_date = models.DateField("تاريخ الاعتراف")
    # مهجور (مراجعة 15 ديسمبر): كان ربطًا مرجعيًا للفاتورة بلا ربط
    # محاسبي، فيُعترف بالإيراد ثم تُرحَّل الفاتورة بالإيراد نفسه فيتضاعف
    # الإيراد وتبقى ذمة العميل قائمة رغم سداده. البديل المحاسبي
    # CustomerAdvanceAllocation (مدين 2140 / دائن 1100). يُحتفظ بالحقل
    # لقراءة السجلات التاريخية فقط، ويرفض recognize_customer_advance
    # أي اعتراف جديد مربوط بفاتورة. الاعتراف بلا فاتورة يبقى ممكنًا
    # بصلاحية أعلى.
    sales_invoice = models.ForeignKey(
        "retail.SalesInvoice",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفاتورة المستند إليها",
        related_name="advance_recognitions",
    )
    revenue_account_code = models.CharField("حساب الإيراد", max_length=16, default="4000")
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="advance_recognition",
    )
    reversed = models.BooleanField("معكوس", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "اعتراف بإيراد دفعة مقدمة"
        verbose_name_plural = "اعترافات إيراد الدفعات المقدمة"
        ordering = ["-recognition_date", "-id"]

    def __str__(self):
        return f"{self.advance.number} — {self.amount}"


class CustomerAdvanceScheduleLine(models.Model):
    """سطر إطفاء شهري لدفعة مقدمة ذات مدة خدمة (بند ٢٢/٢٦).

    الجدول يُولَّد مرة واحدة عند تسجيل المدة، ويقسّم مبلغ الدفعة على
    شهور الخدمة. الإيراد لا يُعترف به إلا بترحيل سطر شهره (مدين 2140 /
    دائن الإيراد)، فلا يُصفَّر الالتزام يوم القبض لخدمة لم تُؤدَّ بعد.
    السطر المرحّل يبقى مرتبطًا بقيد الاعتراف؛ وعكس الاعتراف يعيده
    PENDING ليُرحَّل من جديد.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "غير مرحّل"
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    advance = models.ForeignKey(
        "retail.CustomerAdvance",
        on_delete=models.CASCADE,
        verbose_name="الدفعة المقدمة",
        related_name="schedule_lines",
    )
    sequence = models.PositiveSmallIntegerField("الترتيب")
    period_year = models.PositiveSmallIntegerField("السنة")
    period_month = models.PositiveSmallIntegerField("الشهر")
    period_end = models.DateField("نهاية الشهر")
    amount = models.DecimalField("المبلغ", **MONEY)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    recognition = models.OneToOneField(
        "retail.CustomerAdvanceRecognition",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="قيد الاعتراف",
        related_name="schedule_line",
    )
    posted_at = models.DateTimeField("تاريخ الترحيل", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "سطر إطفاء دفعة مقدمة"
        verbose_name_plural = "سطور إطفاء الدفعات المقدمة"
        ordering = ["advance", "sequence"]
        unique_together = [("advance", "sequence")]

    def __str__(self):
        return f"{self.advance.number} — {self.period_year}-{self.period_month:02d} ({self.amount})"


class CustomerAdvanceAllocation(models.Model):
    """تخصيص دفعة مقدمة على فاتورة بيع: مدين 2140 / دائن 1100.

    هذا هو الربط المحاسبي الفعلي (بمبلغ وقيد)، لا حقل مرجعي: تخصيص
    10,000 على فاتورة 10,000 يُطفئ التزام 2140 ويسدّد ذمة 1100 بلا
    إيراد جديد، فالإيراد يُعترف به مرة واحدة في قيد الفاتورة.

    القيد مستقل عن قيد الفاتورة، فيُعكس التخصيص وحده (من مساره أو من
    دفتر اليومية) أو تُرفض فاتورته حتى يُعكس، على قاعدة عكس الإيصالات
    المرتبطة والاستهلاك المكافئ للمورّد.
    """

    advance = models.ForeignKey(
        CustomerAdvance, on_delete=models.PROTECT, verbose_name="الدفعة المقدمة", related_name="allocations"
    )
    invoice = models.ForeignKey(
        "retail.SalesInvoice",
        on_delete=models.PROTECT,
        verbose_name="الفاتورة",
        related_name="advance_allocations",
    )

    class Origin(models.TextChoices):
        # AUTO: استهلاك تلقائي عند ترحيل الفاتورة (الأقدم أولًا).
        # MANUAL: قرار محاسب صريح على دفعة وفاتورة محددتين. يستثني
        # مبلغه وحده من الاستهلاك التلقائي؛ وإخراج الدفعة كلها من
        # التلقائي يحتاج قفل lock_auto_allocation على الدفعة.
        AUTO = "AUTO", "تلقائي عند ترحيل الفاتورة"
        MANUAL = "MANUAL", "يدوي من المحاسب"

    amount = models.DecimalField("المبلغ المخصص", **MONEY)
    # فاتورة أجنبية: مبلغ التخصيص بالجنيه، والقيمة الدفترية للجزء
    # المسدد والمبلغ الأجنبي المقابل يُحفظان لحظة التخصيص — بهما يُحسب
    # الفرق المحقق (4710/5710) ولا يعود نصيب الجزء المسدد من فروق
    # إعادة التقييم إلى المتبقي. فاتورة أساسية: تبقى الثلاثة فارغة.
    settled_fc = models.DecimalField("المبلغ الأجنبي المسدد", null=True, blank=True, **MONEY)
    settled_base = models.DecimalField("المسدد من المستحق الأصلي", null=True, blank=True, **MONEY)
    carrying_settled = models.DecimalField("القيمة الدفترية المسددة", null=True, blank=True, **MONEY)
    allocation_date = models.DateField("تاريخ التخصيص")
    origin = models.CharField("مصدر التخصيص", max_length=8, choices=Origin.choices, default=Origin.AUTO)
    journal_entry = models.OneToOneField(
        "accounting.JournalEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="customer_advance_allocation",
    )
    reversed = models.BooleanField("معكوس", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "تخصيص دفعة مقدمة على فاتورة"
        verbose_name_plural = "تخصيصات الدفعات المقدمة"
        ordering = ["-allocation_date", "-id"]

    def __str__(self):
        return f"{self.advance.number} ← {self.invoice.number}: {self.amount}"


class CustomerAdvanceRefund(models.Model):
    """رد جزئي/كلي من دفعة مقدمة: مدين 2140 / دائن الخزينة.

    ردّ نقد للعميل مقابل تخفيض التزام الإيراد المقدم — لا يمس 1100
    ولا الإيراد. السقف هو الرصيد غير المستهلك (غير المعترف به وغير
    المخصص وغير المردود سابقًا)، فيبقى الالتزام المتبقي قائمًا.
    """

    advance = models.ForeignKey(
        CustomerAdvance, on_delete=models.PROTECT, verbose_name="الدفعة المقدمة", related_name="refunds"
    )
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="حساب الخزينة/البنك",
        related_name="customer_advance_refunds",
    )
    treasury_transaction = models.OneToOneField(
        "treasury.TreasuryTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حركة الخزينة",
        related_name="customer_advance_refund",
    )
    amount = models.DecimalField("المبلغ", **MONEY)
    refund_date = models.DateField("تاريخ الرد")
    reversed = models.BooleanField("معكوس", default=False)
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="أنشأها"
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "رد من دفعة مقدمة"
        verbose_name_plural = "ردود الدفعات المقدمة"
        ordering = ["-refund_date", "-id"]

    def __str__(self):
        return f"{self.advance.number} — رد {self.amount}"


class SalesInvoiceAdjustmentItem(models.Model):
    """بند إضافة/خصم مرن خاص بعميل على فواتير البيع والخدمات."""

    class Kind(models.TextChoices):
        ADDITION = "ADDITION", "إضافة"
        DEDUCTION = "DEDUCTION", "خصم"

    class CalcType(models.TextChoices):
        FIXED = "FIXED", "مبلغ ثابت"
        PERCENT = "PERCENT", "نسبة من قيمة الفاتورة قبل الضريبة"

    class ReturnPolicy(models.TextChoices):
        REVERSE_PROPORTIONALLY = "REVERSE_PROPORTIONALLY", "يُعكس بنسبة المرتجع"
        KEEP = "KEEP", "يبقى ولا يُعكس عند المرتجع"

    company = models.ForeignKey("core.Company", on_delete=models.CASCADE, related_name="sales_adjustment_items")
    customer = models.ForeignKey(
        "partners.Customer", on_delete=models.CASCADE, verbose_name="العميل", related_name="sales_adjustment_items"
    )
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=Kind.choices)
    calc_type = models.CharField("طريقة الحساب", max_length=12, choices=CalcType.choices, default=CalcType.FIXED)
    value = models.DecimalField("القيمة", max_digits=14, decimal_places=4, default=Decimal("0"))
    account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        verbose_name="الحساب المقابل",
        related_name="sales_adjustment_items",
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    return_policy = models.CharField(
        "سياسة المرتجع",
        max_length=24,
        choices=ReturnPolicy.choices,
        default=ReturnPolicy.REVERSE_PROPORTIONALLY,
    )
    apply_by_default = models.BooleanField("يُطبق افتراضيًا", default=False)
    is_active = models.BooleanField("نشط", default=True)
    sort_order = models.PositiveIntegerField("الترتيب", default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "بند إضافة/خصم فاتورة بيع"
        verbose_name_plural = "بنود إضافات وخصومات فواتير البيع"
        ordering = ["customer__name", "sort_order", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(value__gte=0), name="sales_adj_item_value_nonneg"),
            models.CheckConstraint(condition=models.Q(tax_rate__gte=0), name="sales_adj_item_tax_nonneg"),
        ]


class SalesInvoiceAdjustment(models.Model):
    """لقطة بند مطبق على فاتورة بيع/خدمة — لا تتغير بتعديل التعريف.

    amount بعملة الفاتورة؛ الإجماليات والقيد بالعملة الأساسية بعد
    التحويل بسعر صرف الفاتورة.
    """

    invoice = models.ForeignKey(SalesInvoice, on_delete=models.CASCADE, related_name="adjustments")
    item = models.ForeignKey(SalesInvoiceAdjustmentItem, on_delete=models.PROTECT, related_name="applied_adjustments")
    name = models.CharField("الاسم", max_length=128)
    kind = models.CharField("النوع", max_length=12, choices=SalesInvoiceAdjustmentItem.Kind.choices)
    amount = models.DecimalField("المبلغ", **MONEY)
    # لقطة تعريف البند وقت التطبيق: النسبة أو المبلغ المقطوع. `amount`
    # ناتج الحساب، وهذان يبقيان للعرض على الورقة مهما تغيّر التعريف بعدها
    # (تغيير «2%» إلى «5%» لا يغيّر ورقة فاتورة قديمة).
    calc_type = models.CharField(
        "طريقة الحساب",
        max_length=12,
        choices=SalesInvoiceAdjustmentItem.CalcType.choices,
        default=SalesInvoiceAdjustmentItem.CalcType.FIXED,
    )
    value = models.DecimalField("قيمة التعريف وقت التطبيق", max_digits=14, decimal_places=4, default=Decimal("0"))
    account = models.ForeignKey(
        "accounting.ChartOfAccount", on_delete=models.PROTECT, related_name="applied_sales_adjustments"
    )
    tax_rate = models.DecimalField("نسبة الضريبة %", max_digits=7, decimal_places=4, default=Decimal("0"))
    return_policy = models.CharField(
        "سياسة المرتجع",
        max_length=24,
        choices=SalesInvoiceAdjustmentItem.ReturnPolicy.choices,
        default=SalesInvoiceAdjustmentItem.ReturnPolicy.REVERSE_PROPORTIONALLY,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "إضافة/خصم مطبق على فاتورة بيع"
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["invoice", "item"], name="uniq_sales_adj_invoice_item"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="sales_adj_amount_nonneg"),
        ]

    @property
    def signed_amount(self):
        return self.amount if self.kind == SalesInvoiceAdjustmentItem.Kind.ADDITION else -self.amount

    @property
    def signed_tax(self):
        tax = (self.amount * self.tax_rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return tax if self.kind == SalesInvoiceAdjustmentItem.Kind.ADDITION else -tax


class SalesmanCommissionSettings(models.Model):
    """ربط حسابات عمولة المندوبين لكل شركة — بلا إنشاء صامت في الشجرة.

    غياب الربط لا يمنع ترحيل فاتورة بلا عمولة؛ يمنع فقط ترحيل فاتورة
    عليها مندوب ونسبة أكبر من صفر، برسالة تسمّي الربط الناقص.
    """

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="salesman_commission_settings",
    )
    expense_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب مصروف عمولة المندوبين",
        related_name="+",
    )
    payable_account = models.ForeignKey(
        "accounting.ChartOfAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="حساب عمولة المندوبين المستحقة",
        related_name="+",
    )

    class Meta:
        verbose_name = "ربط حسابات عمولة المندوبين"
        verbose_name_plural = "ربط حسابات عمولة المندوبين"

    def __str__(self):
        return f"عمولات المندوبين — {self.company_id}"


class SalesmanCommission(models.Model):
    """نسبة عمولة مندوب المبيعات الافتراضية لكل شركة (تُنسخ على الفاتورة)."""

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="salesman_commissions",
    )
    salesman = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name="المندوب",
        related_name="commission_settings",
    )
    rate = models.DecimalField("النسبة %", max_digits=5, decimal_places=2, default=Decimal("0"))
    is_active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "نسبة عمولة مندوب"
        verbose_name_plural = "نسب عمولات المندوبين"
        constraints = [
            models.UniqueConstraint(fields=["company", "salesman"], name="uniq_salesman_commission_company_user"),
        ]

    def __str__(self):
        return f"{self.salesman_id} — {self.rate}%"


class SalesmanCommissionSettlement(NumberedDocumentMixin, models.Model):
    """سداد عمولة مندوب مستحقة (٢٢٣٠) من الخزينة.

    الاستحقاق يُثبت عند ترحيل الفاتورة (مدين مصروف العمولة / دائن ٢٢٣٠)،
    وهذا المستند يقفله: صرف من خزينة الفرع بقيد مدين ٢٢٣٠ / دائن الخزينة.
    السداد لا يتجاوز رصيد العمولة المستحقة للمندوب (استحقاقات الفواتير
    المرحّلة ناقص السدادات المرحّلة)، فيُمنع صرف عمولة لم تُستحق.
    """

    class Status(models.TextChoices):
        POSTED = "POSTED", "مرحّل"
        REVERSED = "REVERSED", "معكوس"

    company = models.ForeignKey(
        "core.Company",
        on_delete=models.CASCADE,
        verbose_name="الشركة",
        related_name="salesman_commission_settlements",
    )
    branch = models.ForeignKey(
        "core.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="الفرع",
        related_name="salesman_commission_settlements",
    )
    salesman = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        verbose_name="المندوب",
        related_name="commission_settlements",
    )
    number = models.CharField("رقم السند", max_length=32, blank=True, default="")
    settlement_date = models.DateField("تاريخ السداد")
    treasury_account = models.ForeignKey(
        "treasury.TreasuryAccount",
        on_delete=models.PROTECT,
        verbose_name="خزينة الصرف",
        related_name="salesman_commission_settlements",
    )
    amount = models.DecimalField("المبلغ المسدَّد", **MONEY)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.POSTED)
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="القيد",
        related_name="+",
    )
    notes = models.TextField("ملاحظات", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="أنشأها",
        related_name="+",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        verbose_name = "سداد عمولة مندوب"
        verbose_name_plural = "سداد عمولات المندوبين"

    def __str__(self):
        return f"{self.number or self.pk} — {self.amount}"
